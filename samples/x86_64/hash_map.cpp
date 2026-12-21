// Open-addressing hash map; one PERF_LABEL region for live profiling.
// REQUIRES: x86_64, g++
// RUN: g++ -O3 -std=c++20 -I %S/../../lib -c %s -o %t.o && g++ %t.o -o %t.bin
// RUN: perf benchmark %t.o:'flat_map_find(unsigned long)' --data.arg0=42 -m throughput --dcache=hot,warm,cool,cold --branch=predictable,unpredictable --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// RUN: perf profile -f find_begin..find_end -- %t.bin
// RUN: perf benchmark %t.bin:'flat_map_find(unsigned long)' -e duration_time --data.arg0=42 --json %t.hash_map.json -m throughput --dcache=hot,warm,cool,cold --branch=predictable,unpredictable --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// RUN: perf optimize %t.bin --list -- %t.hash_map.json
// RUN: perf optimize %t.bin --output %t.opt --opt peephole -- %t.hash_map.json
// RUN: %t.opt
// TIP: pin --dcache=hot for table probes, --branch=predictable for probe branches, or -m throughput; add -e cycles

#include <perf/perf.h>

#include <array>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <span>

class FlatMap {
public:
    static constexpr std::size_t capacity = 1024;

    enum class State : std::uint8_t { empty, occupied, erased };

    struct Entry {
        std::uint64_t key{0};
        std::int64_t value{0};
        State state{State::empty};
    };

    [[nodiscard]] static constexpr auto hash(std::uint64_t key) noexcept
        -> std::uint64_t {
        key ^= key >> 33;
        key *= 0xff51afd7ed558ccdULL;
        key ^= key >> 33;
        key *= 0xc4ceb9fe1a85ec53ULL;
        key ^= key >> 33;
        return key;
    }

    void insert(std::uint64_t key, std::int64_t value) {
        auto slot = static_cast<std::size_t>(hash(key) & (capacity - 1));
        auto reusable = capacity;
        auto replaced = false;
        while (slots_[slot].state != State::empty) {
            if (slots_[slot].state == State::occupied &&
                slots_[slot].key == key) {
                slots_[slot].value = value;
                replaced = true;
                break;
            }
            if (slots_[slot].state == State::erased && reusable == capacity) {
                reusable = slot;
            }
            slot = (slot + 1) & (capacity - 1);
        }
        if (!replaced) {
            if (reusable != capacity) {
                slot = reusable;
            }
            slots_[slot] = Entry{key, value, State::occupied};
        }
    }

    [[nodiscard]] bool find(std::uint64_t key, std::int64_t& value) const {
        auto found = false;
        auto slot = static_cast<std::size_t>(hash(key) & (capacity - 1));
        while (slots_[slot].state != State::empty) {
            if (slots_[slot].state == State::occupied &&
                slots_[slot].key == key) {
                value = slots_[slot].value;
                found = true;
                break;
            }
            slot = (slot + 1) & (capacity - 1);
        }
        return found;
    }

    [[nodiscard]] bool erase(std::uint64_t key) {
        auto erased = false;
        auto slot = static_cast<std::size_t>(hash(key) & (capacity - 1));
        while (slots_[slot].state != State::empty) {
            if (slots_[slot].state == State::occupied &&
                slots_[slot].key == key) {
                slots_[slot].state = State::erased;
                erased = true;
                break;
            }
            slot = (slot + 1) & (capacity - 1);
        }
        return erased;
    }

private:
    std::array<Entry, capacity> slots_{};
};

consteval auto build_table()
    -> std::array<FlatMap::Entry, FlatMap::capacity> {
    auto table = std::array<FlatMap::Entry, FlatMap::capacity>{};
    for (std::uint64_t key = 1; key <= 512; ++key) {
        auto slot = static_cast<std::size_t>(
            FlatMap::hash(key) & (FlatMap::capacity - 1));
        while (table[slot].state != FlatMap::State::empty) {
            slot = (slot + 1) & (FlatMap::capacity - 1);
        }
        table[slot] = FlatMap::Entry{
            key, static_cast<std::int64_t>(key * 7), FlatMap::State::occupied};
    }
    return table;
}

constexpr auto lookup_table = build_table();

[[nodiscard]] auto flat_map_find(std::uint64_t key) -> std::int64_t {
    const auto table = std::span{lookup_table};
    auto result = std::int64_t{-1};
    auto slot = static_cast<std::size_t>(
        FlatMap::hash(key) & (FlatMap::capacity - 1));
    while (table[slot].state != FlatMap::State::empty) {
        if (table[slot].state == FlatMap::State::occupied &&
            table[slot].key == key) {
            result = table[slot].value;
            break;
        }
        slot = (slot + 1) & (FlatMap::capacity - 1);
    }
    return result;
}

int main() {
    FlatMap map;
    for (std::uint64_t key = 1; key <= 512; ++key) {
        map.insert(key, static_cast<std::int64_t>(key * 7));
    }

    auto found = std::int64_t{0};
    auto checksum = std::int64_t{0};
    PERF_LABEL(find_begin);
    for (std::uint64_t key = 1; key <= 512; ++key) {
        if (map.find(key, found)) {
            checksum += found;
        }
    }
    PERF_LABEL(find_end);

    for (std::uint64_t key = 1; key <= 256; ++key) {
        static_cast<void>(map.erase(key));
    }

    auto missed = std::int64_t{0};
    for (std::uint64_t key = 1; key <= 256; ++key) {
        if (!map.find(key, missed)) {
            checksum -= static_cast<std::int64_t>(key);
        }
    }
    const auto flat = flat_map_find(42);
    std::printf("checksum=%lld flat=%lld\n", static_cast<long long>(checksum),
                static_cast<long long>(flat));
    return checksum == 886400 && flat == 294 ? 0 : 1;
}
