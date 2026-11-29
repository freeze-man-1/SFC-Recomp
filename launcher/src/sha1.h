#pragma once
// SHA-1 (FIPS 180-4), for checking the player's game files against known hashes. Not for security.
#include <array>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <string>

class Sha1
{
public:
    void update(const void *data, size_t size)
    {
        const auto *p = static_cast<const uint8_t *>(data);
        m_length += size;
        while (size > 0)
        {
            const size_t take = std::min(size, sizeof(m_block) - m_used);
            std::memcpy(m_block + m_used, p, take);
            m_used += take;
            p += take;
            size -= take;
            if (m_used == sizeof(m_block))
            {
                compress(m_block);
                m_used = 0;
            }
        }
    }

    std::string hex()
    {
        const uint64_t bits = m_length * 8u;
        const uint8_t pad = 0x80;
        update(&pad, 1);
        const uint8_t zero = 0;
        while (m_used != 56)
            update(&zero, 1);
        uint8_t len[8];
        for (int i = 0; i < 8; ++i)
            len[i] = static_cast<uint8_t>(bits >> (56 - 8 * i));
        update(len, 8);
        static const char *digits = "0123456789abcdef";
        std::string out;
        for (uint32_t v : m_h)
            for (int s = 28; s >= 0; s -= 4)
                out += digits[(v >> s) & 15u];
        return out;
    }

private:
    static uint32_t rol(uint32_t v, int n) { return (v << n) | (v >> (32 - n)); }

    void compress(const uint8_t *b)
    {
        uint32_t w[80];
        for (int i = 0; i < 16; ++i)
            w[i] = (uint32_t(b[4 * i]) << 24) | (uint32_t(b[4 * i + 1]) << 16) | (uint32_t(b[4 * i + 2]) << 8) | b[4 * i + 3];
        for (int i = 16; i < 80; ++i)
            w[i] = rol(w[i - 3] ^ w[i - 8] ^ w[i - 14] ^ w[i - 16], 1);
        uint32_t a = m_h[0], bb = m_h[1], c = m_h[2], d = m_h[3], e = m_h[4];
        for (int i = 0; i < 80; ++i)
        {
            uint32_t f, k;
            if (i < 20)
                f = (bb & c) | (~bb & d), k = 0x5A827999u;
            else if (i < 40)
                f = bb ^ c ^ d, k = 0x6ED9EBA1u;
            else if (i < 60)
                f = (bb & c) | (bb & d) | (c & d), k = 0x8F1BBCDCu;
            else
                f = bb ^ c ^ d, k = 0xCA62C1D6u;
            const uint32_t t = rol(a, 5) + f + e + k + w[i];
            e = d;
            d = c;
            c = rol(bb, 30);
            bb = a;
            a = t;
        }
        m_h[0] += a;
        m_h[1] += bb;
        m_h[2] += c;
        m_h[3] += d;
        m_h[4] += e;
    }

    std::array<uint32_t, 5> m_h{0x67452301u, 0xEFCDAB89u, 0x98BADCFEu, 0x10325476u, 0xC3D2E1F0u};
    uint8_t m_block[64]{};
    size_t m_used = 0;
    uint64_t m_length = 0;
};
