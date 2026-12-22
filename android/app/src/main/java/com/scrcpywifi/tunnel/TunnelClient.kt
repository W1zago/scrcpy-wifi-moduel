package com.scrcpywifi.tunnel

import org.json.JSONObject
import java.io.IOException
import java.io.InputStream
import java.io.OutputStream
import java.net.InetSocketAddress
import java.net.Socket
import java.security.SecureRandom
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicLong
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLSocket
import javax.net.ssl.X509TrustManager

/**
 * Куди телефон підключається: напряму до ПК або через власний relay користувача.
 * label — і для показу, і для запам'ятовування "що спрацювало минулого разу".
 */
sealed class Endpoint(val label: String) {
    class Direct(val host: String) : Endpoint(host)
    class Relay(val server: RelayServer) : Endpoint("relay ${server.address}")
}

/**
 * Телефонна сторона тунелю: тримає control-з'єднання з ПК і на кожен запит "open"
 * з'єднує adbd цього телефону (127.0.0.1:5555) з ПК окремим data-з'єднанням.
 * ПК шукаємо спершу за його адресами, потім через relay-сервери зі списку.
 */
class TunnelClient(
    private val cfg: PairConfig,
    private val deviceName: String,
    private val listener: Listener,
    private var preferredHost: String? = null,
    private val relays: List<RelayServer> = cfg.relays,
) {
    companion object {
        /** Перевірити relay (адреса і пароль). null — працює, інакше причина. Блокує потік. */
        fun probeRelay(server: RelayServer): String? = try {
            Socket().use { raw ->
                raw.connect(InetSocketAddress(server.host, server.port), 5000)
                raw.soTimeout = 8000
                relayRequest(raw, JSONObject().put("t", "probe"), server)
                null
            }
        } catch (e: Exception) {
            e.message ?: e.javaClass.simpleName
        }

        /** Перший рядок до relay і його відповідь; після "ok" по сокету йдуть сирі байти. */
        private fun relayRequest(raw: Socket, msg: JSONObject, server: RelayServer) {
            msg.put("v", 1).put("key", server.key)
            val out = raw.getOutputStream()
            out.write((msg.toString() + "\n").toByteArray(Charsets.UTF_8))
            out.flush()
            // побайтно: одразу за "ok" піде TLS від ПК, його не можна з'їсти буфером
            val resp = JSONObject(TunnelProtocol.readLine(raw.getInputStream()))
            if (resp.optString("t") != "ok") {
                throw IOException("relay ${server.address}: ${resp.optString("msg", "refused")}")
            }
        }
    }

    private val endpoints: List<Endpoint> =
        cfg.hosts.map { Endpoint.Direct(it) } + relays.map { Endpoint.Relay(it) }
    interface Listener {
        fun onConnecting(host: String)
        fun onConnected(host: String)
        fun onDisconnected(reason: String, retryInMs: Long)
        fun onAdbdUnreachable(port: Int)
        fun onTraffic(activeConnections: Int, up: Long, down: Long)
    }

    @Volatile private var running = false
    @Volatile private var control: SSLSocket? = null
    @Volatile private var currentEndpoint: Endpoint? = null
    private val controlWriteLock = Any()
    private val eventLock = Any()
    private val retryLock = Object()
    private var wakeRetry = false
    private val pool = Executors.newCachedThreadPool()
    private val sockets = ConcurrentHashMap.newKeySet<Socket>()
    private val active = AtomicInteger(0)
    private val bytesUp = AtomicLong(0)   // телефон -> ПК (відео)
    private val bytesDown = AtomicLong(0)

    private val sslContext: SSLContext = SSLContext.getInstance("TLS").apply {
        init(null, arrayOf(PinnedTrustManager(cfg.fingerprint)), SecureRandom())
    }

    fun start() {
        if (running) return
        running = true
        Thread(::runLoop, "tunnel-control").start()
    }

    /** Після повернення звідси слухач більше не отримає жодної події. */
    fun stop() {
        synchronized(eventLock) { running = false }
        // Не в UI-потоці: закриття TLS-сокета пише в мережу
        Thread({ sockets.forEach { closeQuietly(it) } }, "tunnel-close").start()
        synchronized(retryLock) { wakeRetry = true; retryLock.notifyAll() }
        pool.shutdownNow()
    }

    /** Мережа змінилась (Wi-Fi <-> мобільна): старе з'єднання вже мертве — перепідключитись одразу. */
    fun onNetworkChanged() {
        closeQuietly(control)
        synchronized(retryLock) { wakeRetry = true; retryLock.notifyAll() }
    }

    val lastGoodHost: String? get() = preferredHost

    /** Подія слухачу; від зупиненого клієнта — ніколи (його місце вже міг зайняти новий). */
    private inline fun emit(event: Listener.() -> Unit) = synchronized(eventLock) {
        if (running) listener.event()
    }

    private fun runLoop() {
        var backoff = 1000L
        while (running) {
            try {
                val (ep, sock) = connectControl()
                backoff = 1000L
                control = sock
                currentEndpoint = ep
                preferredHost = ep.label
                emit { onConnected(ep.label) }
                controlLoop(sock)
                emit { onDisconnected("connection closed", backoff) }
            } catch (e: Exception) {
                if (!running) break
                emit { onDisconnected(e.message ?: e.javaClass.simpleName, backoff) }
            } finally {
                closeQuietly(control)
                control?.let { sockets.remove(it) }
                control = null
            }
            if (!running) break
            waitForRetry(backoff)
            backoff = (backoff * 2).coerceAtMost(30_000L)
        }
    }

    private fun waitForRetry(ms: Long) {
        synchronized(retryLock) {
            val deadline = System.currentTimeMillis() + ms
            while (!wakeRetry && running) {
                val left = deadline - System.currentTimeMillis()
                if (left <= 0) break
                retryLock.wait(left)
            }
            wakeRetry = false
        }
    }

    /** Перебрати адреси ПК і relay: спершу те, що спрацювало минулого разу. */
    private fun connectControl(): Pair<Endpoint, SSLSocket> {
        val order = endpoints.sortedBy { if (it.label == preferredHost) 0 else 1 }
        var last: Exception? = null
        for (ep in order) {
            if (!running) break
            emit { onConnecting(ep.label) }
            try {
                return ep to openAuthed(ep, "control", 0)
            } catch (e: Exception) {
                last = e
            }
        }
        throw last ?: IOException("no PC address")
    }

    /** Сокет одразу в [sockets], щоб stop() обірвав і незавершене підключення; прибирає викликач. */
    private fun openAuthed(ep: Endpoint, role: String, connId: Int): SSLSocket {
        val raw = Socket()
        sockets.add(raw)
        try {
            if (!running) throw IOException("stopped")
            val (host, port) = when (ep) {
                is Endpoint.Direct -> ep.host to cfg.port
                is Endpoint.Relay -> ep.server.host to ep.server.port
            }
            raw.connect(InetSocketAddress(host, port), 5000)
            raw.tcpNoDelay = true
            raw.keepAlive = true
            if (ep is Endpoint.Relay) {
                raw.soTimeout = 20_000 // relay чекає, поки ПК прийме дзвінок (до 15 с)
                relayRequest(raw, JSONObject().put("t", "dial").put("room", RelayServer.roomFor(cfg.fingerprint)), ep.server)
            }
            // TLS — наскрізний до ПК навіть через relay: PinnedTrustManager перевіряє сертифікат ПК
            val s = sslContext.socketFactory.createSocket(raw, host, port, true) as SSLSocket
            s.soTimeout = 15_000
            s.startHandshake() // PinnedTrustManager перевіряє відбиток сертифіката ПК
            val input = s.inputStream
            val out = s.outputStream
            val ch = JSONObject(TunnelProtocol.readLine(input))
            if (ch.optString("t") != "challenge") throw IOException("unexpected reply from the PC")
            val hello = JSONObject()
                .put("t", "hello")
                .put("v", TunnelProtocol.VERSION)
                .put("dev", cfg.dev)
                .put("role", role)
                .put("id", connId)
                .put("mac", TunnelProtocol.mac(cfg.secret, ch.getString("nonce"), role, connId))
                .put("name", deviceName)
            out.write((hello.toString() + "\n").toByteArray(Charsets.UTF_8))
            out.flush()
            val resp = JSONObject(TunnelProtocol.readLine(input))
            if (resp.optString("t") != "ok") {
                throw IOException("PC rejected the phone: ${resp.optString("msg")} (pair again)")
            }
            sockets.add(s)
            if (!running) throw IOException("stopped")
            return s
        } catch (e: Exception) {
            closeQuietly(raw)
            throw e
        } finally {
            sockets.remove(raw)
        }
    }

    private fun controlLoop(sock: SSLSocket) {
        sock.soTimeout = 60_000 // ПК пінгує кожні 15 с; тиша 60 с = з'єднання мертве
        val input = sock.inputStream.buffered()
        while (running) {
            val msg = JSONObject(TunnelProtocol.readLine(input))
            when (msg.optString("t")) {
                "ping" -> sendControl(JSONObject().put("t", "pong").put("ts", msg.opt("ts")))
                "open" -> {
                    val id = msg.getInt("id")
                    pool.execute { openData(id) }
                }
            }
        }
    }

    private fun sendControl(msg: JSONObject) {
        val s = control ?: return
        synchronized(controlWriteLock) {
            val out = s.outputStream
            out.write((msg.toString() + "\n").toByteArray(Charsets.UTF_8))
            out.flush()
        }
    }

    private fun openData(id: Int) {
        val adbd = Socket()
        try {
            adbd.connect(InetSocketAddress("127.0.0.1", cfg.adbdPort), 3000)
            adbd.tcpNoDelay = true
        } catch (e: IOException) {
            closeQuietly(adbd)
            emit { onAdbdUnreachable(cfg.adbdPort) }
            runCatching {
                sendControl(JSONObject().put("t", "fail").put("id", id)
                    .put("msg", "adbd not reachable on the phone (127.0.0.1:${cfg.adbdPort})"))
            }
            return
        }
        val ep = currentEndpoint
        val tunnel = try {
            if (ep == null) throw IOException("not connected")
            openAuthed(ep, "data", id)
        } catch (e: Exception) {
            closeQuietly(adbd)
            return
        }
        tunnel.soTimeout = 0
        sockets.add(adbd)
        report(active.incrementAndGet())
        try {
            val down = pool.submit { pump(tunnel.inputStream, adbd.outputStream, bytesDown) }
            pump(adbd.inputStream, tunnel.outputStream, bytesUp)
            closeQuietly(tunnel)
            closeQuietly(adbd)
            runCatching { down.get() }
        } catch (_: Exception) {
        } finally {
            closeQuietly(tunnel)
            closeQuietly(adbd)
            sockets.remove(adbd)
            sockets.remove(tunnel)
            report(active.decrementAndGet())
        }
    }

    private fun pump(input: InputStream, out: OutputStream, counter: AtomicLong) {
        val buf = ByteArray(64 * 1024)
        try {
            while (true) {
                val n = input.read(buf)
                if (n < 0) break
                out.write(buf, 0, n)
                out.flush()
                counter.addAndGet(n.toLong())
            }
        } catch (_: IOException) {
        }
    }

    private fun report(activeNow: Int) = emit { onTraffic(activeNow, bytesUp.get(), bytesDown.get()) }

    fun traffic(): Triple<Int, Long, Long> = Triple(active.get(), bytesUp.get(), bytesDown.get())

    private fun closeQuietly(s: Socket?) {
        try {
            s?.close()
        } catch (_: Exception) {
        }
    }
}

/** Довіряємо тільки сертифікату ПК з відбитком зі спарювання (certificate pinning). */
class PinnedTrustManager(private val fingerprint: String) : X509TrustManager {
    override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) {
        throw CertificateException("client certificates are not used")
    }

    override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?) {
        val leaf = chain?.firstOrNull() ?: throw CertificateException("no PC certificate")
        val actual = TunnelProtocol.sha256Hex(leaf.encoded)
        if (!java.security.MessageDigest.isEqual(actual.toByteArray(), fingerprint.toByteArray())) {
            throw CertificateException("PC certificate does not match the pairing (pair again)")
        }
    }

    override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
}
