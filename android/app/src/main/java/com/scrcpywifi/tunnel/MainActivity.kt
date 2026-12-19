package com.scrcpywifi.tunnel

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.PowerManager
import android.provider.Settings
import android.text.InputType
import android.view.View
import android.view.WindowInsets
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import java.net.InetSocketAddress
import java.net.Socket

class MainActivity : Activity() {
    private lateinit var pairText: TextView
    private lateinit var stateText: TextView
    private lateinit var adbdText: TextView
    private lateinit var trafficText: TextView
    private lateinit var toggle: Button
    private lateinit var battery: Button
    private lateinit var linkInput: EditText

    private val statusListener: (StatusBus.Status) -> Unit = { s -> runOnUiThread { render(s) } }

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
        val pm = getSystemService(PowerManager::class.java)
        battery.visibility = if (pm.isIgnoringBatteryOptimizations(packageName)) View.GONE else View.VISIBLE
    }

    override fun onPause() {
        StatusBus.remove(statusListener)
        super.onPause()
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
            linkInput.setText("")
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

    private fun render(s: StatusBus.Status) {
        val cfg = PairStore.load(this)
        pairText.text = if (cfg == null) {
            getString(R.string.not_paired)
        } else {
            getString(R.string.paired_with, cfg.pcName) + "\n" +
                getString(R.string.pc_addresses, cfg.hosts.joinToString(", "), cfg.port)
        }
        stateText.text = when (s.state) {
            StatusBus.State.STOPPED -> getString(R.string.state_stopped)
            StatusBus.State.CONNECTING -> getString(R.string.state_connecting) +
                (if (s.host.isNotEmpty()) " (${s.host})" else "")
            StatusBus.State.CONNECTED -> getString(R.string.state_connected, cfg?.pcName ?: "", s.host)
            StatusBus.State.RETRYING -> getString(R.string.state_retrying, s.detail)
        }
        trafficText.text = getString(R.string.traffic, s.active, human(s.up), human(s.down))
        trafficText.visibility = if (s.up + s.down > 0) View.VISIBLE else View.GONE
        toggle.setText(if (s.state == StatusBus.State.STOPPED) R.string.connect else R.string.disconnect)
        toggle.isEnabled = cfg != null
        if (s.adbdMissing) adbdText.text = getString(R.string.adbd_missing, cfg?.adbdPort ?: 5555)
    }

    /** Чи слухає adbd цього телефону TCP-порт (adb tcpip 5555 скидається після перезавантаження). */
    private fun checkAdbd() {
        val port = PairStore.load(this)?.adbdPort ?: 5555
        adbdText.text = getString(R.string.adbd_checking)
        Thread {
            val ok = try {
                Socket().use { it.connect(InetSocketAddress("127.0.0.1", port), 700) }
                true
            } catch (_: Exception) {
                false
            }
            runOnUiThread {
                adbdText.text = if (ok) getString(R.string.adbd_ok, port) else getString(R.string.adbd_missing, port)
            }
        }.start()
    }

    private fun human(b: Long): String = when {
        b >= 1L shl 30 -> "%.1f GB".format(b / (1L shl 30).toDouble())
        b >= 1L shl 20 -> "%.1f MB".format(b / (1L shl 20).toDouble())
        b >= 1L shl 10 -> "%.0f KB".format(b / (1L shl 10).toDouble())
        else -> "$b B"
    }

    private fun buildUi() {
        val pad = (16 * resources.displayMetrics.density).toInt()
        val col = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad, pad, pad)
        }
        fun text(size: Float = 15f) = TextView(this).apply {
            textSize = size
            setPadding(0, pad / 2, 0, pad / 2)
        }.also { col.addView(it) }

        text(22f).setText(R.string.app_name)
        pairText = text()
        stateText = text(18f)
        trafficText = text(13f)
        toggle = Button(this).apply { setOnClickListener { onToggle() } }.also { col.addView(it) }
        adbdText = text(13f)
        text(13f).setText(R.string.how_to)
        battery = Button(this).apply {
            setText(R.string.battery)
            setOnClickListener {
                @Suppress("BatteryLife")
                startActivity(
                    Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:$packageName"))
                )
            }
        }.also { col.addView(it) }
        linkInput = EditText(this).apply {
            hint = "scrcpywifi://pair?…"
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
            isSingleLine = true
        }.also { col.addView(it) }
        Button(this).apply {
            setText(R.string.save_link)
            setOnClickListener { savePairing(linkInput.text.toString()) }
        }.also { col.addView(it) }
        val root = ScrollView(this).apply { addView(col) }
        // targetSdk 35: вікно малюється під системними панелями — відступаємо самі
        root.setOnApplyWindowInsetsListener { v, insets ->
            val bars = if (Build.VERSION.SDK_INT >= 30) {
                insets.getInsets(WindowInsets.Type.systemBars()).let { intArrayOf(it.top, it.bottom) }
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
