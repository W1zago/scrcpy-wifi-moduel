package com.scrcpywifi.tunnel

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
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

    // Посилання з relay і без адрес ПК (tools/scrcpy_wifi/tunnel.py pairing_link(relays=...))
    private val pythonRelayLink = "scrcpywifi://pair?v=1&h=&p=29555" +
        "&fp=abababababababababababababababababababababababababababababababab" +
        "&d=0123456789abcdef&k=AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8&n=MY+PC&a=5555" +
        "&r=pw-1%40vps.example.com%3A29556%2C%5B2001%3Adb8%3A%3A9%5D%3A4000"

    @Test
    fun parsesPythonRelayLink() {
        val c = PairConfig.parse(pythonRelayLink)
        assertEquals(emptyList<String>(), c.hosts)
        assertEquals(
            listOf(RelayServer("vps.example.com", 29556, "pw-1"), RelayServer("2001:db8::9", 4000, "")),
            c.relays,
        )
        assertEquals(c, PairConfig.parse(c.toLink()))
        // без адрес ПК і без relay — нема куди підключатись
        assertThrows(IllegalArgumentException::class.java) {
            PairConfig.parse(pythonRelayLink.substringBefore("&r="))
        }
    }

    @Test
    fun relayAddressRules() {
        assertEquals(RelayServer("vps.example.com", RelayServer.DEFAULT_PORT, ""), RelayServer.parse("vps.example.com"))
        assertEquals(RelayServer("1.2.3.4", 4000, "pw"), RelayServer.parse("1.2.3.4:4000", "pw"))
        assertEquals(RelayServer("2001:db8::1", 4000, "pw"), RelayServer.parse("pw@[2001:db8::1]:4000"))
        assertEquals("2001:db8::1", RelayServer.parse("2001:db8::1").host)
        assertEquals(5, RelayServer.parse("tcp://h:5/").port)
        for (bad in listOf("", "h:0", "h:99999", "h:x", "a b:1", "[::1", "h:1,h:2")) {
            assertThrows(bad, IllegalArgumentException::class.java) { RelayServer.parse(bad) }
        }
        assertThrows(IllegalArgumentException::class.java) { RelayServer.parse("h:1", "bad key with spaces") }
        val list = listOf(RelayServer.parse("k-1@a.example:1"), RelayServer.parse("[::1]:2"))
        assertEquals("k-1@a.example:1,[::1]:2", RelayServer.formatList(list))
        assertEquals(list, RelayServer.parseList("k-1@a.example:1,[::1]:2,garbage@@:"))
    }

    @Test
    fun samePairingIgnoresAddressesOnly() {
        val a = PairConfig(listOf("192.168.1.2"), 29555, "ab".repeat(32), "dev1", "secret", "PC", 5555)
        assertTrue(a.samePairing(a.copy(hosts = listOf("10.0.0.5"), port = 1, pcName = "Other")))
        assertFalse(a.samePairing(a.copy(fingerprint = "cd".repeat(32))))
        assertFalse(a.samePairing(a.copy(secret = "other")))
        assertFalse(a.samePairing(a.copy(dev = "dev2")))
    }

    @Test
    fun relayRoomMatchesPython() {
        // той самий вектор, що в tests/python/test_relay.py::test_room_known_vector
        assertEquals("48c8b156e4bf2a4323b0f0785f3d0e33", RelayServer.roomFor("ab".repeat(32)))
        assertEquals("48c8b156e4bf2a4323b0f0785f3d0e33", RelayServer.roomFor("AB".repeat(32)))
    }

    @Test
    fun readLineStopsAtNewline() {
        val input = ByteArrayInputStream("{\"t\":\"ok\"}\nRAW".toByteArray())
        assertEquals("{\"t\":\"ok\"}", TunnelProtocol.readLine(input))
        assertEquals('R'.code, input.read()) // сирі байти після рядка не з'їдені
    }
}
