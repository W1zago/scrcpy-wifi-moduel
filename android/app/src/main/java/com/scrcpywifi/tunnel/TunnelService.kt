package com.scrcpywifi.tunnel

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.ConnectivityManager
import android.net.Network
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager

/** Фоновий сервіс: живе, поки користувач не натисне "Відключити". */
class TunnelService : Service(), TunnelClient.Listener {
    companion object {
        private const val ACTION_START = "com.scrcpywifi.tunnel.START"
        private const val ACTION_RESTART = "com.scrcpywifi.tunnel.RESTART"
        private const val ACTION_STOP = "com.scrcpywifi.tunnel.STOP"
        private const val CHANNEL = "tunnel"
        private const val NOTIF_ID = 1

        fun start(ctx: Context) {
            ctx.startForegroundService(Intent(ctx, TunnelService::class.java).setAction(ACTION_START))
        }

        /** Перечитати налаштування без зупинки сервісу: stop() + start() підряд Android
         *  може виконати так, що сервіс зникне або програма впаде. */
        fun restart(ctx: Context) {
            ctx.startService(Intent(ctx, TunnelService::class.java).setAction(ACTION_RESTART))
        }

        fun stop(ctx: Context) {
            ctx.startService(Intent(ctx, TunnelService::class.java).setAction(ACTION_STOP))
        }
    }

    private var client: TunnelClient? = null
    private var cfg: PairConfig? = null
    private var wakeLock: PowerManager.WakeLock? = null
    private var lastNetwork: Network? = null
    private var watchingNetwork = false
    private val handler = Handler(Looper.getMainLooper())
    private val trafficTick = object : Runnable {
        override fun run() {
            val c = client ?: return
            val (active, up, down) = c.traffic()
            StatusBus.update { it.copy(active = active, up = up, down = down) }
            handler.postDelayed(this, 2000)
        }
    }
    private val netCallback = object : ConnectivityManager.NetworkCallback() {
        override fun onAvailable(network: Network) {
            val prev = lastNetwork
            lastNetwork = network
            if (prev != null && prev != network) client?.onNetworkChanged()
        }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            shutdown(startId)
            return START_NOT_STICKY
        }
        if (intent?.action == ACTION_RESTART) {
            if (client == null) { // тунель уже зупинили — вмикати його сам не просили
                stopSelf(startId)
                return START_NOT_STICKY
            }
            client?.stop()
            client = null
        }
        // ACTION_START або перезапуск системою (intent == null)
        startInForeground(getString(R.string.state_connecting))
        if (client == null) {
            val c = PairStore.load(this)
            if (c == null) {
                shutdown(startId)
                return START_NOT_STICKY
            }
            cfg = c
            client = TunnelClient(c, Build.MODEL ?: "Android", this, PairStore.lastHost(this),
                PairStore.relays(this)).also { it.start() }
            if (!watchingNetwork) {
                getSystemService(ConnectivityManager::class.java).registerDefaultNetworkCallback(netCallback)
                watchingNetwork = true
            }
            releaseWakeLock()
            StatusBus.post(StatusBus.Status(StatusBus.State.CONNECTING))
            handler.removeCallbacks(trafficTick)
            handler.postDelayed(trafficTick, 2000)
        }
        return START_STICKY
    }

    private fun stopClient() {
        handler.removeCallbacks(trafficTick)
        client?.stop()
        client = null
        if (watchingNetwork) {
            runCatching { getSystemService(ConnectivityManager::class.java).unregisterNetworkCallback(netCallback) }
            watchingNetwork = false
            lastNetwork = null
        }
        releaseWakeLock()
    }

    private fun shutdown(startId: Int) {
        stopClient()
        StatusBus.post(StatusBus.Status(StatusBus.State.STOPPED))
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf(startId) // якщо вже чекає новий «Підключити» — сервіс лишається
    }

    override fun onDestroy() {
        stopClient()
        if (StatusBus.current.state != StatusBus.State.STOPPED) {
            StatusBus.post(StatusBus.Status(StatusBus.State.STOPPED))
        }
        super.onDestroy()
    }

    // ---- TunnelClient.Listener (викликається з фонових потоків) ----

    override fun onConnecting(host: String) {
        StatusBus.update { it.copy(state = StatusBus.State.CONNECTING, host = host, detail = "") }
        notifyText(getString(R.string.state_connecting))
    }

    override fun onConnected(host: String) {
        PairStore.saveLastHost(this, host)
        StatusBus.update { it.copy(state = StatusBus.State.CONNECTED, host = host, detail = "", adbdMissing = false) }
        notifyText(getString(R.string.state_connected, cfg?.pcName ?: "", host))
    }

    override fun onDisconnected(reason: String, retryInMs: Long) {
        StatusBus.update { it.copy(state = StatusBus.State.RETRYING, detail = reason, active = 0) }
        notifyText(getString(R.string.state_retrying, reason))
        releaseWakeLock()
    }

    override fun onAdbdUnreachable(port: Int) {
        StatusBus.update { it.copy(adbdMissing = true) }
        notifyText(getString(R.string.adbd_missing, port))
    }

    override fun onTraffic(activeConnections: Int, up: Long, down: Long) {
        StatusBus.update { it.copy(active = activeConnections, up = up, down = down) }
        // Поки йде дзеркалення — не даємо процесору заснути з вимкненим екраном
        if (activeConnections > 0) acquireWakeLock() else releaseWakeLock()
    }

    // ---- сповіщення / wakelock ----

    private fun buildNotification(text: String): Notification {
        val nm = getSystemService(NotificationManager::class.java)
        if (nm.getNotificationChannel(CHANNEL) == null) {
            nm.createNotificationChannel(
                NotificationChannel(CHANNEL, getString(R.string.notif_channel), NotificationManager.IMPORTANCE_LOW)
            )
        }
        val open = PendingIntent.getActivity(
            this, 0, Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE
        )
        val stop = PendingIntent.getService(
            this, 1, Intent(this, TunnelService::class.java).setAction(ACTION_STOP), PendingIntent.FLAG_IMMUTABLE
        )
        return Notification.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.ic_tunnel)
            .setContentTitle(getString(R.string.app_name))
            .setContentText(text)
            .setStyle(Notification.BigTextStyle().bigText(text))
            .setContentIntent(open)
            .setOngoing(true)
            .addAction(Notification.Action.Builder(null, getString(R.string.notif_stop), stop).build())
            .build()
    }

    private fun startInForeground(text: String) {
        val n = buildNotification(text)
        if (Build.VERSION.SDK_INT >= 34) {
            startForeground(NOTIF_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
        } else {
            startForeground(NOTIF_ID, n)
        }
    }

    private fun notifyText(text: String) {
        if (client == null) return
        getSystemService(NotificationManager::class.java).notify(NOTIF_ID, buildNotification(text))
    }

    @Synchronized
    private fun acquireWakeLock() {
        if (wakeLock?.isHeld == true) return
        wakeLock = getSystemService(PowerManager::class.java)
            .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "scrcpywifi:tunnel")
            .apply { acquire(6 * 60 * 60 * 1000L) }
    }

    @Synchronized
    private fun releaseWakeLock() {
        wakeLock?.let { if (it.isHeld) it.release() }
        wakeLock = null
    }
}
