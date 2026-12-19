package com.scrcpywifi.tunnel

import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/**
 * Справжній TunnelClient проти Python-сервера з лаунчера.
 * Запускає tests/python/interop_tunnel.py (передає посилання через TUNNEL_TEST_LINK);
 * без цієї змінної тест пропускається.
 */
class TunnelClientInteropTest {
    @Test
    fun clientTalksToPythonServer() {
        val link = System.getenv("TUNNEL_TEST_LINK")
        assumeTrue("TUNNEL_TEST_LINK not set", !link.isNullOrEmpty())
        val seconds = System.getenv("TUNNEL_TEST_SECONDS")?.toLongOrNull() ?: 20L
        val connected = CountDownLatch(1)
        var maxActive = 0
        var lastUp = 0L
        val client = TunnelClient(PairConfig.parse(link!!), "InteropTest", object : TunnelClient.Listener {
            override fun onConnecting(host: String) = println("connecting $host")
            override fun onConnected(host: String) {
                println("connected $host")
                connected.countDown()
            }
            override fun onDisconnected(reason: String, retryInMs: Long) = println("disconnected: $reason")
            override fun onAdbdUnreachable(port: Int) = println("adbd unreachable $port")
            override fun onTraffic(activeConnections: Int, up: Long, down: Long) {
                maxActive = maxOf(maxActive, activeConnections)
                lastUp = up
            }
        })
        client.start()
        try {
            assertTrue("did not connect to the Python server", connected.await(15, TimeUnit.SECONDS))
            Thread.sleep(seconds * 1000)
        } finally {
            client.stop()
        }
        println("maxActive=$maxActive up=$lastUp")
        assertTrue("no data connection was opened", maxActive >= 1)
        assertTrue("no bytes went through the tunnel", lastUp > 0)
    }
}
