package com.scrcpywifi.tunnel

import java.io.ByteArrayOutputStream
import java.io.EOFException
import java.io.IOException
import java.io.InputStream
import java.net.URI
import java.net.URLDecoder
import java.security.MessageDigest
import java.util.Base64
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

/**
 * Протокол v1 зворотного тунелю — те саме, що tools/scrcpy_wifi/tunnel.py на ПК.
 * Тут тільки чистий JVM-код (без Android API), щоб його можна було тестувати.
 */
object TunnelProtocol {
    const val VERSION = 1
    private const val MAX_LINE = 4096

    fun mac(secretB64: String, nonce: String, role: String, connId: Int): String {
        val m = Mac.getInstance("HmacSHA256")
        m.init(SecretKeySpec(b64uDecode(secretB64), "HmacSHA256"))
        return hex(m.doFinal("scrcpy-wifi-tunnel/$VERSION|$nonce|$role|$connId".toByteArray(Charsets.UTF_8)))
    }

    fun b64uDecode(s: String): ByteArray = Base64.getUrlDecoder().decode(s)

    fun hex(b: ByteArray): String = b.joinToString("") { "%02x".format(it) }

    fun sha256Hex(b: ByteArray): String = hex(MessageDigest.getInstance("SHA-256").digest(b))

    /** Прочитати рядок до '\n' побайтно — щоб не захопити сирі байти ADB, що йдуть одразу за ним. */
    fun readLine(input: InputStream): String {
        val buf = ByteArrayOutputStream()
        while (true) {
            val b = input.read()
            if (b < 0) throw EOFException("connection closed")
            if (b == '\n'.code) break
            buf.write(b)
            if (buf.size() > MAX_LINE) throw IOException("protocol line too long")
        }
        return buf.toString("UTF-8")
    }
}

/**
 * Власний relay-сервер (tools/relay_server.py, користувач запускає його сам на своєму VPS).
 * Формат як у tools/scrcpy_wifi/relay.py: "host", "host:port", "[v6]:port", "key@host:port".
 */
data class RelayServer(val host: String, val port: Int, val key: String = "") {
    /** Адреса без пароля — для показу і як ідентифікатор. */
    val address: String get() = if (host.contains(":")) "[$host]:$port" else "$host:$port"

    fun format(): String = if (key.isNotEmpty()) "$key@$address" else address

    fun sameServer(o: RelayServer) = host.equals(o.host, ignoreCase = true) && port == o.port

    companion object {
        const val DEFAULT_PORT = 29556
        private val KEY_RE = Regex("^[A-Za-z0-9._~-]{0,128}$")

        fun parse(text: String, keyArg: String = ""): RelayServer {
            var s = text.trim()
            for (prefix in listOf("tcp://", "relay://")) {
                if (s.lowercase().startsWith(prefix)) s = s.substring(prefix.length)
            }
            s = s.trimEnd('/')
            var key = keyArg.trim()
            if (s.contains("@")) {
                val at = s.lastIndexOf('@')
                if (key.isEmpty()) key = s.substring(0, at)
                s = s.substring(at + 1)
            }
            var portText = DEFAULT_PORT.toString()
            val host: String
            if (s.startsWith("[")) {
                val end = s.indexOf(']')
                require(end > 0) { "bad IPv6 address" }
                host = s.substring(1, end)
                val rest = s.substring(end + 1)
                if (rest.isNotEmpty()) {
                    require(rest.startsWith(":")) { "bad address" }
                    portText = rest.substring(1)
                }
            } else if (s.count { it == ':' } == 1) {
                host = s.substringBefore(':')
                portText = s.substringAfter(':')
            } else {
                host = s
            }
            val port = portText.toIntOrNull() ?: throw IllegalArgumentException("bad port")
            require(host.isNotBlank() && host.none { it in " /,@?#" }) { "bad host" }
            require(port in 1..65535) { "bad port" }
            require(KEY_RE.matches(key)) { "the key may contain only letters, digits and . _ ~ -" }
            return RelayServer(host.trim(), port, key)
        }

        fun parseList(text: String): List<RelayServer> =
            text.split(",").map { it.trim() }.filter { it.isNotEmpty() }
                .mapNotNull { runCatching { parse(it) }.getOrNull() }

        fun formatList(list: List<RelayServer>): String = list.joinToString(",") { it.format() }

        /** Кімната на relay: з відбитку сертифіката ПК — так само рахує ПК (relay.room_for). */
        fun roomFor(fingerprint: String): String =
            TunnelProtocol.sha256Hex("scrcpy-wifi-relay/1|${fingerprint.lowercase()}".toByteArray(Charsets.UTF_8))
                .substring(0, 32)
    }
}

/** Дані спарювання з посилання scrcpywifi://pair?... */
data class PairConfig(
    val hosts: List<String>,
    val port: Int,
    val fingerprint: String,
    val dev: String,
    val secret: String,
    val pcName: String,
    val adbdPort: Int,
    val relays: List<RelayServer> = emptyList(),
) {
    /** Те саме спарювання з тим самим ПК (могли змінитись лише адреси). */
    fun samePairing(o: PairConfig): Boolean =
        fingerprint == o.fingerprint && dev == o.dev && secret == o.secret

    fun toLink(): String {
        fun enc(s: String) = java.net.URLEncoder.encode(s, "UTF-8")
        return "scrcpywifi://pair?v=${TunnelProtocol.VERSION}&h=${enc(hosts.joinToString(","))}" +
            "&p=$port&fp=$fingerprint&d=${enc(dev)}&k=${enc(secret)}&n=${enc(pcName)}&a=$adbdPort" +
            (if (relays.isNotEmpty()) "&r=${enc(RelayServer.formatList(relays))}" else "")
    }

    companion object {
        fun parse(link: String): PairConfig {
            val uri = URI(link.trim())
            require(uri.scheme == "scrcpywifi" && uri.host == "pair") { "not a scrcpywifi://pair link" }
            val q = (uri.rawQuery ?: "").split("&").filter { it.contains("=") }.associate {
                val (k, v) = it.split("=", limit = 2)
                URLDecoder.decode(k, "UTF-8") to URLDecoder.decode(v, "UTF-8")
            }
            val hosts = (q["h"] ?: "").split(",").map { it.trim() }.filter { it.isNotEmpty() }
            val port = q["p"]?.toIntOrNull() ?: 0
            val fp = (q["fp"] ?: "").lowercase()
            val dev = q["d"] ?: ""
            val secret = q["k"] ?: ""
            val relays = RelayServer.parseList(q["r"] ?: "")
            require(hosts.isNotEmpty() || relays.isNotEmpty()) { "no PC address" }
            require(port in 1..65535) { "bad port" }
            require(fp.length == 64 && fp.all { it in "0123456789abcdef" }) { "bad certificate fingerprint" }
            require(dev.isNotEmpty()) { "no device id" }
            require(runCatching { TunnelProtocol.b64uDecode(secret).size >= 16 }.getOrDefault(false)) { "bad key" }
            return PairConfig(
                hosts = hosts,
                port = port,
                fingerprint = fp,
                dev = dev,
                secret = secret,
                pcName = q["n"] ?: "",
                adbdPort = q["a"]?.toIntOrNull()?.takeIf { it in 1..65535 } ?: 5555,
                relays = relays,
            )
        }
    }
}
