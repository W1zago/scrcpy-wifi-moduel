package com.scrcpywifi.tunnel

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.net.InetAddress
import java.net.ServerSocket
import java.net.SocketTimeoutException
import java.util.Collections

/** stop() під час підключення: з'єднання рветься одразу, а слухач більше нічого не чує. */
class TunnelClientStopTest {
    @Test
    fun stopInterruptsHandshakeAndSilencesListener() {
        ServerSocket(0, 5, InetAddress.getByName("127.0.0.1")).use { silentPc ->
            silentPc.soTimeout = 5000
            val events = Collections.synchronizedList(mutableListOf<String>())
            val cfg = PairConfig(
                hosts = listOf("127.0.0.1"), port = silentPc.localPort, fingerprint = "ab".repeat(32),
                dev = "d", secret = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8", pcName = "PC", adbdPort = 5555,
            )
            val client = TunnelClient(cfg, "phone", object : TunnelClient.Listener {
                override fun onConnecting(host: String) { events += "connecting" }
                override fun onConnected(host: String) { events += "connected" }
                override fun onDisconnected(reason: String, retryInMs: Long) { events += "disconnected" }
                override fun onAdbdUnreachable(port: Int) { events += "adbd" }
                override fun onTraffic(activeConnections: Int, up: Long, down: Long) { events += "traffic" }
            })
            client.start()
            silentPc.accept().use { sock -> // ПК прийняв з'єднання, але на TLS не відповідає
                sock.soTimeout = 5000
                sock.getInputStream().read()
                client.stop()
                val closed = try {
                    while (sock.getInputStream().read() >= 0) Unit
                    true
                } catch (_: SocketTimeoutException) {
                    false
                } catch (_: java.io.IOException) {
                    true
                }
                assertTrue("stop() must close the unfinished connection", closed)
            }
            Thread.sleep(300)
            assertEquals(listOf("connecting"), events.toList())
        }
    }
}
