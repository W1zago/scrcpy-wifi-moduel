#include "../src/common/fec.h"
#include "test_common.h"
#include <vector>

static std::vector<uint8_t> make_chunk(int i, size_t len) {
    std::vector<uint8_t> c(len);
    for (size_t b = 0; b < len; ++b) c[b] = static_cast<uint8_t>(i * 10 + b);
    return c;
}

int main() {
    std::printf("=== test_fec ===\n");

    // Encoder: група готова рівно на 10-му чанку, індекси 0..9
    // Decoder: 1 втрата відновлюється з parity 0 байт-у-байт
    {
        FecEncoder enc;
        FecDecoder dec;
        std::vector<uint8_t> chunks[FEC_DATA_SHARDS];
        for (size_t i = 0; i < FEC_DATA_SHARDS; ++i) chunks[i] = make_chunk((int)i, 100);

        uint32_t group = 0;
        uint16_t idx = 0;
        for (size_t i = 0; i < FEC_DATA_SHARDS; ++i) {
            bool ready = enc.add_data(chunks[i].data(), chunks[i].size(), group, idx);
            CHECK(ready == (i == FEC_DATA_SHARDS - 1));
            CHECK(idx == i);
        }
        CHECK(group != 0);

        std::array<std::vector<uint8_t>, FEC_PARITY_SHARDS> parity;
        enc.get_parity_packets(group, parity);
        CHECK(parity[0].size() == 100);

        const size_t lost = 3;
        for (size_t i = 0; i < FEC_DATA_SHARDS; ++i) {
            if (i == lost) continue;
            CHECK(!dec.receive_packet(group, (uint16_t)i, chunks[i].data(), chunks[i].size(), false));
        }
        CHECK(dec.receive_packet(group, 0, parity[0].data(), parity[0].size(), true));

        std::array<std::vector<uint8_t>, FEC_DATA_SHARDS> recovered;
        CHECK(dec.get_recovered_data(group, recovered));
        CHECK(recovered[lost] == chunks[lost]);
        for (size_t i = 0; i < FEC_DATA_SHARDS; ++i) CHECK(recovered[i] == chunks[i]);
    }

    // Без втрат — група завершується на останньому data-пакеті
    {
        FecEncoder enc;
        FecDecoder dec;
        uint32_t group = 0;
        uint16_t idx = 0;
        std::vector<uint8_t> chunk(50, 0xAB);
        for (size_t i = 0; i < FEC_DATA_SHARDS; ++i) enc.add_data(chunk.data(), chunk.size(), group, idx);

        bool complete = false;
        for (size_t i = 0; i < FEC_DATA_SHARDS; ++i) {
            complete = dec.receive_packet(group, (uint16_t)i, chunk.data(), chunk.size(), false);
        }
        CHECK(complete);
    }

    // 2 втрати XOR не відновлює — група не має вважатись завершеною
    {
        FecEncoder enc;
        FecDecoder dec;
        uint32_t group = 0;
        uint16_t idx = 0;
        std::vector<uint8_t> chunks[FEC_DATA_SHARDS];
        for (size_t i = 0; i < FEC_DATA_SHARDS; ++i) {
            chunks[i] = make_chunk((int)i, 64);
            enc.add_data(chunks[i].data(), chunks[i].size(), group, idx);
        }
        std::array<std::vector<uint8_t>, FEC_PARITY_SHARDS> parity;
        enc.get_parity_packets(group, parity);

        for (size_t i = 2; i < FEC_DATA_SHARDS; ++i) {
            dec.receive_packet(group, (uint16_t)i, chunks[i].data(), chunks[i].size(), false);
        }
        CHECK(!dec.receive_packet(group, 0, parity[0].data(), parity[0].size(), true));
        std::array<std::vector<uint8_t>, FEC_DATA_SHARDS> out;
        CHECK(!dec.get_recovered_data(group, out));
    }

    // Невалідні індекси відкидаються
    {
        FecDecoder dec;
        uint8_t b = 0;
        CHECK(!dec.receive_packet(1, (uint16_t)FEC_DATA_SHARDS, &b, 1, false));
        CHECK(!dec.receive_packet(1, (uint16_t)FEC_PARITY_SHARDS, &b, 1, true));
    }

    // reset_group переходить на наступну групу
    {
        FecEncoder enc;
        uint32_t g1 = 0, g2 = 0;
        uint16_t idx = 0;
        uint8_t b = 1;
        for (size_t i = 0; i < FEC_DATA_SHARDS; ++i) enc.add_data(&b, 1, g1, idx);
        enc.reset_group(g1);
        enc.add_data(&b, 1, g2, idx);
        CHECK(g2 == g1 + 1);
        CHECK(idx == 0);
    }

    return TEST_RESULT("FEC");
}
