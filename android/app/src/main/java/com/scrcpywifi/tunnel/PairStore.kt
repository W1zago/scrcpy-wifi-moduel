package com.scrcpywifi.tunnel

import android.content.Context
import java.util.concurrent.CopyOnWriteArraySet

/** Збережене спарювання (один ПК). */
object PairStore {
    private const val PREFS = "tunnel"

    fun load(ctx: Context): PairConfig? {
        val link = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString("link", null) ?: return null
        return runCatching { PairConfig.parse(link) }.getOrNull()
    }

    fun save(ctx: Context, cfg: PairConfig) {
        ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
            .putString("link", cfg.toLink())
            .remove("last_host")
            .apply()
    }

    fun lastHost(ctx: Context): String? =
        ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString("last_host", null)

    fun saveLastHost(ctx: Context, host: String) {
        ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putString("last_host", host).apply()
    }
}

/** Стан тунелю для екрана і сповіщення (оновлюється з потоків сервісу). */
object StatusBus {
    enum class State { STOPPED, CONNECTING, CONNECTED, RETRYING }

    data class Status(
        val state: State,
        val host: String = "",
        val detail: String = "",
        val active: Int = 0,
        val up: Long = 0,
        val down: Long = 0,
        val adbdMissing: Boolean = false,
    )

    @Volatile var current = Status(State.STOPPED)
        private set
    private val listeners = CopyOnWriteArraySet<(Status) -> Unit>()

    fun post(s: Status) {
        current = s
        listeners.forEach { it(s) }
    }

    fun update(f: (Status) -> Status) = post(f(current))

    fun add(l: (Status) -> Unit) {
        listeners.add(l)
    }

    fun remove(l: (Status) -> Unit) {
        listeners.remove(l)
    }
}
