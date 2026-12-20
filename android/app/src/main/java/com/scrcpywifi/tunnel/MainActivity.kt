package com.scrcpywifi.tunnel

import android.Manifest
import android.annotation.SuppressLint
import android.app.Activity
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.PowerManager
import android.provider.Settings
import android.view.WindowInsets
import android.webkit.JavascriptInterface
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import android.widget.Toast
import org.json.JSONArray
import org.json.JSONObject
import java.net.InetSocketAddress
import java.net.Socket

/**
 * Екран тунелю. Інтерфейс — локальна сторінка assets/web (та сама тема «Quiet Teal»,
 * що й вікно на ПК); тут лише стан, тексти з strings.xml і дії.
 */
class MainActivity : Activity() {
    private lateinit var web: WebView
    private var pageReady = false

    private enum class Adbd { CHECKING, OK, MISSING }
    private var adbd = Adbd.CHECKING

    private val statusListener: (StatusBus.Status) -> Unit = { s -> runOnUiThread { render(s) } }

    // Оновлення з GitHub Releases (AppUpdater.kt)
    private var release: AppUpdater.Release? = null
    private var updateChecked = false
    private var updateBusy = false
    private var installAfterPermission = false
    private val updateFailListener: (String) -> Unit = { text ->
        runOnUiThread {
            updateBusy = false
            sendUpdate(error = text)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        buildUi()
        handleIntent(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleIntent(intent)
    }

    override fun onResume() {
        super.onResume()
        StatusBus.add(statusListener)
        render(StatusBus.current)
        checkAdbd()
        UpdateBus.listener = updateFailListener
        if (installAfterPermission && canInstall()) {
            installAfterPermission = false
            startUpdate()
        }
    }

    override fun onPause() {
        StatusBus.remove(statusListener)
        UpdateBus.listener = null
        super.onPause()
    }

    override fun onDestroy() {
        web.destroy()
        super.onDestroy()
    }

    private fun handleIntent(intent: Intent?) {
        val data = intent?.data ?: return
        if (data.scheme == "scrcpywifi") savePairing(data.toString())
    }

    private fun savePairing(link: String) {
        try {
            val cfg = PairConfig.parse(link)
            val wasRunning = StatusBus.current.state != StatusBus.State.STOPPED
            if (wasRunning) TunnelService.stop(this)
            PairStore.save(this, cfg)
            Toast.makeText(this, getString(R.string.link_saved, cfg.pcName), Toast.LENGTH_LONG).show()
            js("App.pairSaved()")
        } catch (e: IllegalArgumentException) {
            Toast.makeText(this, getString(R.string.link_invalid, e.message ?: ""), Toast.LENGTH_LONG).show()
        }
        render(StatusBus.current)
    }

    private fun onToggle() {
        if (StatusBus.current.state == StatusBus.State.STOPPED) {
            if (PairStore.load(this) == null) {
                Toast.makeText(this, R.string.not_paired, Toast.LENGTH_LONG).show()
                return
            }
            if (Build.VERSION.SDK_INT >= 33 &&
                checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
            ) {
                requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 1)
            }
            TunnelService.start(this)
        } else {
            TunnelService.stop(this)
        }
    }

    /** Стан для сторінки: усі тексти вже перекладені тут, JS лише розставляє їх. */
    private fun render(s: StatusBus.Status) {
        if (!pageReady) return
        val cfg = PairStore.load(this)
        val adbdPort = cfg?.adbdPort ?: 5555
        val adbdState = if (s.adbdMissing) Adbd.MISSING else adbd
        val state = JSONObject()
            .put("paired", cfg != null)
            .put("state", s.state.name)
            .put("pcName", cfg?.pcName ?: "")
            .put("address", cfg?.let { "${it.hosts.joinToString(", ")}:${it.port}" } ?: "")
            .put("notPaired", getString(R.string.not_paired))
            .put(
                "pill", getString(
                    when (s.state) {
                        StatusBus.State.STOPPED -> R.string.pill_stopped
                        StatusBus.State.CONNECTING -> R.string.pill_connecting
                        StatusBus.State.CONNECTED -> R.string.pill_connected
                        StatusBus.State.RETRYING -> R.string.pill_retrying
                    }
                )
            )
            .put(
                "stateText", when (s.state) {
                    StatusBus.State.STOPPED -> getString(R.string.state_stopped)
                    StatusBus.State.CONNECTING -> getString(R.string.state_connecting) +
                        (if (s.host.isNotEmpty()) " (${s.host})" else "")
                    StatusBus.State.CONNECTED -> getString(R.string.state_connected, cfg?.pcName ?: "", s.host)
                    StatusBus.State.RETRYING -> getString(R.string.state_retrying, s.detail)
                }
            )
            .put("toggleText", getString(if (s.state == StatusBus.State.STOPPED) R.string.connect else R.string.disconnect))
            .put("showTraffic", s.up + s.down > 0 || s.state == StatusBus.State.CONNECTED)
            .put("active", s.active)
            .put("up", human(s.up))
            .put("down", human(s.down))
            .put("adbState", adbdState.name.lowercase())
            .put(
                "adbText", when (adbdState) {
                    Adbd.CHECKING -> getString(R.string.adbd_checking)
                    Adbd.OK -> getString(R.string.adbd_ok, adbdPort)
                    Adbd.MISSING -> getString(R.string.adbd_missing, adbdPort)
                }
            )
            .put("relays", JSONArray().also { arr ->
                PairStore.relays(this).forEach {
                    arr.put(JSONObject().put("address", it.address).put("hasKey", it.key.isNotEmpty()))
                }
            })
            .put("showBattery", !getSystemService(PowerManager::class.java).isIgnoringBatteryOptimizations(packageName))
        js("App.render($state)")
    }

    private fun sendTexts() {
        val keys = mapOf(
            "subtitle" to R.string.ui_subtitle,
            "not_paired_title" to R.string.not_paired_title,
            "traffic_title" to R.string.traffic_title,
            "traffic_active" to R.string.traffic_active,
            "traffic_sent" to R.string.traffic_sent,
            "traffic_received" to R.string.traffic_received,
            "pair_title" to R.string.pair_title,
            "pair_step1" to R.string.pair_step1,
            "pair_step2" to R.string.pair_step2,
            "save" to R.string.save_link,
            "copy" to R.string.copy,
            "copied" to R.string.copied,
            "battery" to R.string.battery,
            "how_to_title" to R.string.how_to_title,
            "how_to" to R.string.how_to,
            "relays_title" to R.string.relays_title,
            "relays_hint" to R.string.relays_hint,
            "relays_empty" to R.string.relays_empty,
            "relay_key_hint" to R.string.relay_key_hint,
            "relay_add" to R.string.relay_add,
            "relay_remove" to R.string.relay_remove,
            "relay_key_set" to R.string.relay_key_set,
        )
        val texts = JSONObject().put("lang", resources.configuration.locales[0].language)
        keys.forEach { (k, id) -> texts.put(k, getString(id)) }
        js("App.i18n($texts)")
    }

    // ---------- власні relay-сервери ----------

    private fun addRelay(address: String, key: String) {
        val server = try {
            RelayServer.parse(address, key)
        } catch (e: IllegalArgumentException) {
            Toast.makeText(this, getString(R.string.relay_invalid, e.message ?: ""), Toast.LENGTH_LONG).show()
            return
        }
        PairStore.saveRelays(this, PairStore.relays(this).filterNot { it.sameServer(server) } + server)
        js("App.relayAdded()")
        relaysChanged()
        Thread {
            val err = TunnelClient.probeRelay(server)
            runOnUiThread {
                val text = if (err == null) getString(R.string.relay_ok, server.address)
                           else getString(R.string.relay_fail, server.address, err)
                Toast.makeText(this, text, Toast.LENGTH_LONG).show()
            }
        }.start()
    }

    private fun removeRelay(address: String) {
        val list = PairStore.relays(this)
        val kept = list.filterNot { it.address == address }
        if (kept.size == list.size) return
        PairStore.saveRelays(this, kept)
        Toast.makeText(this, getString(R.string.relay_removed, address), Toast.LENGTH_SHORT).show()
        relaysChanged()
    }

    /** Тунель уже працює — перезапустити, щоб він підхопив новий список серверів. */
    private fun relaysChanged() {
        if (StatusBus.current.state != StatusBus.State.STOPPED) {
            TunnelService.stop(this)
            TunnelService.start(this)
        }
        render(StatusBus.current)
    }

    // ---------- оновлення програми ----------

    private fun canInstall(): Boolean =
        Build.VERSION.SDK_INT < 26 || packageManager.canRequestPackageInstalls()

    /** Один запит до GitHub API; manual — користувач сам натиснув «Перевірити». */
    private fun checkUpdate(manual: Boolean) {
        Thread {
            val rel = try {
                AppUpdater.fetchLatest()
            } catch (_: Exception) {
                if (manual) runOnUiThread { sendUpdate(error = getString(R.string.update_error)) }
                return@Thread
            }
            runOnUiThread {
                release = rel
                updateChecked = true
                sendUpdate()
                val cur = AppUpdater.currentVersion(this)
                if (manual && (rel == null || !AppUpdater.isNewer(rel.version, cur))) {
                    Toast.makeText(this, R.string.update_latest, Toast.LENGTH_SHORT).show()
                }
            }
        }.start()
    }

    private fun startUpdate() {
        val rel = release ?: return
        if (updateBusy) return
        if (!canInstall()) {
            installAfterPermission = true
            Toast.makeText(this, R.string.update_allow, Toast.LENGTH_LONG).show()
            startActivity(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:$packageName")))
            return
        }
        updateBusy = true
        sendUpdate(busyText = getString(R.string.update_downloading_nopct))
        Thread {
            try {
                val apk = AppUpdater.download(this, rel) { pct ->
                    runOnUiThread {
                        sendUpdate(busyText = if (pct >= 0) getString(R.string.update_downloading, pct)
                                              else getString(R.string.update_downloading_nopct), percent = pct)
                    }
                }
                runOnUiThread { sendUpdate(busyText = getString(R.string.update_installing), percent = 100) }
                AppUpdater.install(this, apk)
            } catch (e: Exception) {
                runOnUiThread {
                    updateBusy = false
                    sendUpdate(error = getString(R.string.update_failed, e.message ?: e.javaClass.simpleName))
                }
            }
        }.start()
    }

    /** Стан оновлення для сторінки: показувати картку чи ні, тексти вже перекладені. */
    private fun sendUpdate(busyText: String = "", percent: Int = -1, error: String = "") {
        val cur = AppUpdater.currentVersion(this)
        val rel = release
        val available = rel != null && AppUpdater.isNewer(rel.version, cur)
        val o = JSONObject()
            .put("version", getString(R.string.version_label, cur))
            .put("checkText", getString(R.string.update_check))
            .put("available", available)
            .put("title", getString(R.string.update_title))
            .put("text", if (available) getString(R.string.update_available, rel!!.version, cur) else "")
            .put("note", getString(R.string.update_note))
            .put("button", getString(R.string.update_btn))
            .put("busy", updateBusy)
            .put("busyText", busyText)
            .put("percent", percent)
            .put("error", error)
        js("App.update($o)")
    }

    private fun js(code: String) {
        if (pageReady) web.evaluateJavascript("window.App && $code", null)
    }

    /** Чи слухає adbd цього телефону TCP-порт (adb tcpip 5555 скидається після перезавантаження). */
    private fun checkAdbd() {
        val port = PairStore.load(this)?.adbdPort ?: 5555
        adbd = Adbd.CHECKING
        render(StatusBus.current)
        Thread {
            val ok = try {
                Socket().use { it.connect(InetSocketAddress("127.0.0.1", port), 700) }
                true
            } catch (_: Exception) {
                false
            }
            runOnUiThread {
                adbd = if (ok) Adbd.OK else Adbd.MISSING
                render(StatusBus.current)
            }
        }.start()
    }

    private fun human(b: Long): String = when {
        b >= 1L shl 30 -> "%.1f GB".format(b / (1L shl 30).toDouble())
        b >= 1L shl 20 -> "%.1f MB".format(b / (1L shl 20).toDouble())
        b >= 1L shl 10 -> "%.0f KB".format(b / (1L shl 10).toDouble())
        else -> "$b B"
    }

    /** Методи, які кличе сторінка. Викликаються не з UI-потоку — перекидаємо. */
    inner class Bridge {
        @JavascriptInterface
        fun ready() = runOnUiThread {
            pageReady = true
            sendTexts()
            render(StatusBus.current)
            sendUpdate()
            if (!updateChecked) checkUpdate(manual = false)
        }

        @JavascriptInterface
        fun checkUpdate() = runOnUiThread { this@MainActivity.checkUpdate(manual = true) }

        @JavascriptInterface
        fun installUpdate() = runOnUiThread { startUpdate() }

        @JavascriptInterface
        fun toggle() = runOnUiThread { onToggle() }

        @JavascriptInterface
        fun savePairing(link: String) {
            runOnUiThread { this@MainActivity.savePairing(link) }
        }

        @JavascriptInterface
        fun addRelay(address: String, key: String) = runOnUiThread { this@MainActivity.addRelay(address, key) }

        @JavascriptInterface
        fun removeRelay(address: String) = runOnUiThread { this@MainActivity.removeRelay(address) }

        @JavascriptInterface
        fun copy(text: String) = runOnUiThread {
            getSystemService(ClipboardManager::class.java)
                .setPrimaryClip(ClipData.newPlainText("PC", text))
        }

        @JavascriptInterface
        fun openBatterySettings() = runOnUiThread {
            @Suppress("BatteryLife")
            startActivity(
                Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:$packageName"))
            )
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun buildUi() {
        val bg = Color.parseColor("#101417")
        web = WebView(this).apply {
            setBackgroundColor(bg)
            settings.javaScriptEnabled = true
            // Сторінка повністю локальна: без мережі, без доступу до файлів і content://
            settings.blockNetworkLoads = true
            settings.allowFileAccess = false
            settings.allowContentAccess = false
            webViewClient = object : WebViewClient() {
                // Ніяких переходів: міст доступний тільки нашій сторінці з assets
                override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest) = true
            }
            addJavascriptInterface(Bridge(), "AndroidBridge")
            loadUrl("file:///android_asset/web/index.html")
        }
        val root = FrameLayout(this).apply {
            setBackgroundColor(bg)
            addView(web)
        }
        // targetSdk 35: вікно малюється під системними панелями — відступаємо самі
        root.setOnApplyWindowInsetsListener { v, insets ->
            val bars = if (Build.VERSION.SDK_INT >= 30) {
                insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.ime())
                    .let { intArrayOf(it.top, it.bottom) }
            } else {
                @Suppress("DEPRECATION")
                intArrayOf(insets.systemWindowInsetTop, insets.systemWindowInsetBottom)
            }
            v.setPadding(0, bars[0], 0, bars[1])
            insets
        }
        setContentView(root)
    }
}
