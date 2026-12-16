#pragma once
/**
 * test_common.h — мінімальний тестовий фреймворк без залежностей.
 *
 * CHECK не залежить від NDEBUG (на відміну від assert), тому тести реально
 * перевіряють код і в Release-збірці. Провал не зупиняє тест одразу —
 * рахуємо всі провали і повертаємо ненульовий код з main через TEST_RESULT().
 */

#include <cstdio>

inline int& test_failures() {
    static int n = 0;
    return n;
}

inline void test_check(bool ok, const char* file, int line, const char* expr) {
    if (!ok) {
        std::fprintf(stderr, "  FAIL %s:%d: %s\n", file, line, expr);
        ++test_failures();
    }
}

// Variadic — щоб коми в шаблонах (RingBuffer<int, 8>) не ламали макрос
#define CHECK(...) test_check(static_cast<bool>(__VA_ARGS__), __FILE__, __LINE__, #__VA_ARGS__)

#define TEST_RESULT(name)                                                    \
    (test_failures() == 0                                                    \
        ? (std::printf("All %s tests passed!\n", name), 0)                   \
        : (std::fprintf(stderr, "%s: %d check(s) FAILED\n", name, test_failures()), 1))
