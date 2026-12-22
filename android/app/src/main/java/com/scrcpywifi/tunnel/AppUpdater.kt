package com.scrcpywifi.tunnel

import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInstaller
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.widget.Toast
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL

/**
 * Оновлення самої програми з GitHub Releases: той самий реліз, що й для ПК,
 * файл scrcpy-wifi-tunnel.apk. Ставиться через PackageInstaller — Android сам
 * перевіряє, що підпис збігається, і показує своє вікно підтвердження.
 */
object AppUpdater {
    private const val REPO = "W1zago/scrcpy-wifi-moduel"
    private const val API_LATEST = "https://api.github.com/repos/$REPO/releases/latest"
    const val APK_ASSET = "scrcpy-wifi-tunnel.apk"

    data class Release(val version: String, val apkUrl: String, val size: Long, val page: String)

    fun currentVersion(ctx: Context): String = try {
        ctx.packageManager.getPackageInfo(ctx.packageName, 0).versionName ?: "0"
    } catch (_: Exception) {
        "0"
    }

    /** "1.10.2" -> [1, 10, 2]; нечислові хвости ігноруються. */
    fun versionParts(v: String): List<Int> =
        v.trim().removePrefix("v").split(".").map { p -> p.filter { it.isDigit() }.toIntOrNull() ?: 0 }
            .let { (it + listOf(0, 0, 0)).take(3) }

    fun isNewer(latest: String, current: String): Boolean {
        val a = versionParts(latest)
        val b = versionParts(current)
        for (i in 0 until 3) if (a[i] != b[i]) return a[i] > b[i]
        return false
    }

    /** Розібрати відповідь GitHub API; null, якщо в релізі немає APK. */
    fun parseRelease(json: String): Release? {
        val o = JSONObject(json)
        val tag = o.optString("tag_name").trim().removePrefix("v")
        val assets = o.optJSONArray("assets") ?: return null
        for (i in 0 until assets.length()) {
            val a = assets.getJSONObject(i)
            if (a.optString("name") == APK_ASSET && tag.isNotEmpty()) {
                return Release(tag, a.getString("browser_download_url"), a.optLong("size"),
                    o.optString("html_url"))
            }
        }
        return null
    }

    /** Блокуючий запит — викликати не з UI-потоку. */
    fun fetchLatest(): Release? {
        val c = (URL(API_LATEST).openConnection() as HttpURLConnection).apply {
            connectTimeout = 10_000
            readTimeout = 15_000
            setRequestProperty("Accept", "application/vnd.github+json")
            setRequestProperty("User-Agent", "scrcpy-wifi-tunnel")
        }
        try {
            if (c.responseCode != 200) throw IllegalStateException("GitHub HTTP ${c.responseCode}")
            return parseRelease(c.inputStream.bufferedReader().readText())
        } finally {
            c.disconnect()
        }
    }

    /** Скачати APK у кеш програми. progress(відсоток або -1). Блокуючий. */
    fun download(ctx: Context, rel: Release, progress: (Int) -> Unit): File {
        val dir = File(ctx.cacheDir, "update").apply { mkdirs() }
        val out = File(dir, APK_ASSET)
        val c = (URL(rel.apkUrl).openConnection() as HttpURLConnection).apply {
            connectTimeout = 15_000
            readTimeout = 30_000
            instanceFollowRedirects = true
            setRequestProperty("User-Agent", "scrcpy-wifi-tunnel")
        }
        try {
            if (c.responseCode != 200) throw IllegalStateException("Download HTTP ${c.responseCode}")
            val total = c.contentLengthLong.takeIf { it > 0 } ?: rel.size
            var done = 0L
            var last = -2
            c.inputStream.use { input ->
                out.outputStream().use { output ->
                    val buf = ByteArray(64 * 1024)
                    while (true) {
                        val n = input.read(buf)
                        if (n < 0) break
                        output.write(buf, 0, n)
                        done += n
                        val pct = if (total > 0) (done * 100 / total).toInt() else -1
                        if (pct != last) {
                            last = pct
                            progress(pct)
                        }
                    }
                }
            }
        } finally {
            c.disconnect()
        }
        return out
    }

    /** Віддати APK системному інсталятору; результат прийде в [InstallResultReceiver]. */
    fun install(ctx: Context, apk: File) {
        val installer = ctx.packageManager.packageInstaller
        val params = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL)
        params.setAppPackageName(ctx.packageName)
        if (Build.VERSION.SDK_INT >= 31) {
            params.setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED)
        }
        val id = installer.createSession(params)
        installer.openSession(id).use { session ->
            session.openWrite("app.apk", 0, apk.length()).use { out ->
                apk.inputStream().use { it.copyTo(out) }
                session.fsync(out)
            }
            val flags = PendingIntent.FLAG_UPDATE_CURRENT or
                (if (Build.VERSION.SDK_INT >= 31) PendingIntent.FLAG_MUTABLE else 0)
            val pending = PendingIntent.getBroadcast(
                ctx, id, Intent(ctx, InstallResultReceiver::class.java).setPackage(ctx.packageName), flags
            )
            session.commit(pending.intentSender)
        }
    }
}

/** Відповідь PackageInstaller: показати вікно підтвердження або повідомити про помилку. */
class InstallResultReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        when (intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE)) {
            PackageInstaller.STATUS_PENDING_USER_ACTION -> {
                val confirm = if (Build.VERSION.SDK_INT >= 33) {
                    intent.getParcelableExtra(Intent.EXTRA_INTENT, Intent::class.java)
                } else {
                    @Suppress("DEPRECATION") intent.getParcelableExtra(Intent.EXTRA_INTENT)
                }
                confirm?.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)?.let { context.startActivity(it) }
            }
            PackageInstaller.STATUS_SUCCESS -> Unit // процес програми вже перезапущено системою
            else -> {
                val msg = intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE) ?: ""
                val text = if (msg.contains("INCOMPATIBLE", true) || msg.contains("signature", true)) {
                    context.getString(R.string.update_bad_signature)
                } else {
                    context.getString(R.string.update_failed, msg)
                }
                // Екран відкритий — помилка в картці оновлення; ні — тост зараз і картка потім
                if (!UpdateBus.failed(text)) Toast.makeText(context, text, Toast.LENGTH_LONG).show()
            }
        }
    }
}

/**
 * Стан оновлення живе довше за екран: після повороту нова Activity показує те саме
 * завантаження, а не починає друге. Усі поля — лише з UI-потоку.
 */
object UpdateJob {
    private val main = Handler(Looper.getMainLooper())

    var release: AppUpdater.Release? = null
    var checked = false
    var installAfterPermission = false
    var busy = false
        private set
    var installing = false // APK уже в системного інсталятора
        private set
    var percent = -1
        private set
    private var error: String? = null

    /** Поточний екран: перемалювати картку оновлення. */
    var onChange: (() -> Unit)? = null

    fun start(ctx: Context) {
        val rel = release ?: return
        if (busy) return
        val app = ctx.applicationContext
        busy = true
        installing = false
        percent = -1
        error = null
        onChange?.invoke()
        Thread {
            try {
                val apk = AppUpdater.download(app, rel) { pct ->
                    main.post {
                        percent = pct
                        onChange?.invoke()
                    }
                }
                main.post {
                    installing = true
                    percent = 100
                    onChange?.invoke()
                }
                AppUpdater.install(app, apk)
            } catch (e: Exception) {
                main.post { fail(app.getString(R.string.update_failed, e.message ?: e.javaClass.simpleName)) }
            }
        }.start()
    }

    fun fail(text: String) {
        reset()
        error = text
        onChange?.invoke()
    }

    fun reset() {
        busy = false
        installing = false
        percent = -1
    }

    /** Помилка показується один раз. */
    fun takeError(): String = (error ?: "").also { error = null }
}

/** Повідомити відкритий екран про помилку встановлення. */
object UpdateBus {
    @Volatile
    var listener: ((String) -> Unit)? = null
    private var missed: String? = null

    /** true — екран показав помилку; false — він не на передньому плані, віддамо в takeMissed(). */
    fun failed(text: String): Boolean {
        val l = listener
        if (l == null) missed = text else l(text)
        return l != null
    }

    fun takeMissed(): String? = missed.also { missed = null }
}
