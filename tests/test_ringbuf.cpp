#include "../src/common/ring_buffer.h"
#include "test_common.h"

int main() {
    std::printf("=== test_ringbuf ===\n");

    // RingBuffer: FIFO, переповнення, wrap-around
    {
        RingBuffer<int, 8> rb;
        CHECK(rb.empty());
        CHECK(rb.size() == 0);
        CHECK(RingBuffer<int, 8>::capacity() == 7); // один слот завжди порожній

        for (int i = 0; i < 5; ++i) CHECK(rb.push(i * 10));
        CHECK(rb.size() == 5);

        int v = -1;
        for (int i = 0; i < 3; ++i) {
            CHECK(rb.pop(v));
            CHECK(v == i * 10);
        }
        CHECK(rb.size() == 2);

        // Заповнюємо до межі — індекси перейдуть через кінець масиву
        for (int i = 0; i < 5; ++i) CHECK(rb.push(100 + i));
        CHECK(rb.size() == 7);
        CHECK(!rb.push(999)); // full

        CHECK(rb.pop(v) && v == 30);
        CHECK(rb.pop(v) && v == 40);
        for (int i = 0; i < 5; ++i) CHECK(rb.pop(v) && v == 100 + i);
        CHECK(rb.empty());
        CHECK(!rb.pop(v));
    }

    // UrbPool: ~1.3MB, тому static — на стеку Windows (1MB) переповнило б стек
    {
        static UrbPool pool;
        CHECK(pool.used() == 0);

        UrbSlot* s1 = pool.acquire();
        UrbSlot* s2 = pool.acquire();
        CHECK(s1 != nullptr && s2 != nullptr && s1 != s2);
        CHECK(pool.used() == 2);

        // Буфери вирівняні на сторінку (важливо для DMA)
        CHECK(reinterpret_cast<uintptr_t>(s1->data) % 4096 == 0);

        pool.release(s1);
        pool.release(s2);
        CHECK(pool.used() == 0);

        // Вичерпання пулу
        UrbSlot* all[URB_POOL_SIZE] = {};
        for (size_t i = 0; i < URB_POOL_SIZE; ++i) {
            all[i] = pool.acquire();
            CHECK(all[i] != nullptr);
        }
        CHECK(pool.used() == URB_POOL_SIZE);
        CHECK(pool.acquire() == nullptr);
        for (size_t i = 0; i < URB_POOL_SIZE; ++i) {
            if (all[i]) pool.release(all[i]);
        }
        CHECK(pool.used() == 0);
    }

    return TEST_RESULT("ringbuf");
}
