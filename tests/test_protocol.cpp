#include "../src/common/protocol.h"
#include "test_common.h"
#include <cstring>

int main() {
    std::printf("=== test_protocol ===\n");

    // ADB checksum: 'h'+'o'+'s'+'t'+':'+':' = 562
    {
        const char* data = "host::";
        CHECK(adb_checksum(reinterpret_cast<const uint8_t*>(data), std::strlen(data)) == 562u);
        CHECK(adb_checksum(nullptr, 0) == 0u);
    }

    // ADB validate: magic = command ^ 0xFFFFFFFF
    {
        AdbMessage msg = {};
        msg.command = htole32(A_CNXN);
        msg.magic = htole32(A_CNXN ^ 0xFFFFFFFFu);
        CHECK(adb_validate(&msg));
        msg.magic = 0;
        CHECK(!adb_validate(&msg));
    }

    // Byte swaps: конкретні значення, а не лише round-trip
    {
        CHECK(swap16(0x1234) == 0x3412);
        CHECK(swap32(0x12345678u) == 0x78563412u);
        CHECK(swap64(0x0102030405060708ull) == 0x0807060504030201ull);
        CHECK(swap64(swap64(1234567890123ull)) == 1234567890123ull);
    }

    // Мережевий порядок: hton32 кладе старший байт першим
    {
        uint32_t be = hton32(0x0A0B0C0Du);
        uint8_t bytes[4];
        std::memcpy(bytes, &be, 4);
        CHECK(bytes[0] == 0x0A && bytes[3] == 0x0D);
    }

    // WanHeader hton/ntoh round-trip
    {
        WanHeader h = {};
        h.magic = WAN_MAGIC;
        h.timestamp_us = 1234567890123ull;
        h.fec_group = 42;
        h.fec_index = 5;
        h.flags = WAN_FLAG_FEC_PARITY;
        WanHeader orig = h;
        wan_header_hton(&h);
        CHECK(ntoh32(h.magic) == WAN_MAGIC);
        wan_header_ntoh(&h);
        CHECK(h.magic == orig.magic);
        CHECK(h.timestamp_us == orig.timestamp_us);
        CHECK(h.fec_group == orig.fec_group);
        CHECK(h.fec_index == orig.fec_index);
        CHECK(h.flags == orig.flags);
    }

    // Розміри на дроті (також є static_assert у protocol.h)
    {
        CHECK(sizeof(UsbIpHeaderBase) == 12);
        CHECK(sizeof(UsbIpSubmit) == 44);    // 9*4 + 8
        CHECK(sizeof(UsbIpRetSubmit) == 44); // 9*4 + 8
        CHECK(sizeof(WanHeader) == 20);      // 4 + 8 + 4 + 2 + 2
        CHECK(sizeof(AdbMessage) == 24);
        CHECK(sizeof(USB_DEVICE_DESCRIPTOR) == 18);
        CHECK(sizeof(USB_CONFIG_DESCRIPTOR) == 32);
    }

    // monotonic_us не йде назад
    {
        uint64_t a = monotonic_us();
        uint64_t b = monotonic_us();
        CHECK(b >= a);
        CHECK(a > 0);
    }

    return TEST_RESULT("protocol");
}
