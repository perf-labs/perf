#include <atomic>
#include <cstdint>

namespace {
std::atomic<std::int64_t> counter{0};
}

extern "C" [[nodiscard]] auto increment(std::int64_t value) noexcept -> std::int64_t {
    return counter.fetch_add(value, std::memory_order_relaxed) + value;
}
