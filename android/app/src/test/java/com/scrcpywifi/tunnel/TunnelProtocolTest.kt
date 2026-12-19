package com.scrcpywifi.tunnel

import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test
import java.io.ByteArrayInputStream

class TunnelProtocolTest {
    // Посилання згенероване tools/scrcpy_wifi/tunnel.py (pairing_link) — сумісність з ПК
    private val pythonLink = "scrcpywifi://pair?v=1&h=203.0.113.7%2C2001%3Adb8%3A%3A5%2C192.168.1.20" +
        "&p=29555&fp=abababababababababababababababababababababababababababababababab" +
        "&d=0123456789abcdef&k=AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8&n=MY+PC&a=5555"

    @Test
    fun macMatchesPythonVector() {
        // той самий вектор, що в tests/python/test_tunnel.py::test_mac_known_vector
        assertEquals(
            "6d621981d9d1b1abbc25a678247b6d41774592ec99d6c6972dcead2ccb598440",
            TunnelProtocol.mac("AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8", "00112233", "data", 5),
        )
    }

    @Test
    fun parsesPythonLink() {
        val c = PairConfig.parse(pythonLink)
        assertEquals(listOf("203.0.113.7", "2001:db8::5", "192.168.1.20"), c.hosts)
        assertEquals(29555, c.port)
        assertEquals("ab".repeat(32), c.fingerprint)
        assertEquals("0123456789abcdef", c.dev)
        assertEquals("MY PC", c.pcName)
        assertEquals(5555, c.adbdPort)
        assertEquals(c, PairConfig.parse(c.toLink()))
    }

    @Test
    fun rejectsBadLinks() {
        assertThrows(IllegalArgumentException::class.java) { PairConfig.parse("https://example.com/?h=1") }
        assertThrows(IllegalArgumentException::class.java) {
            PairConfig.parse(pythonLink.replace("fp=abab", "fp=zz"))
        }
        assertThrows(IllegalArgumentException::class.java) { PairConfig.parse(pythonLink.replace("p=29555", "p=0")) }
    }

    @Test
    fun readLineStopsAtNewline() {
        val input = ByteArrayInputStream("{\"t\":\"ok\"}\nRAW".toByteArray())
        assertEquals("{\"t\":\"ok\"}", TunnelProtocol.readLine(input))
        assertEquals('R'.code, input.read()) // сирі байти після рядка не з'їдені
    }
}
