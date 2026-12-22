// REQUIRES: x86_64, g++
// RUN: g++ -O3 -std=c++20 -c dispatch.cpp -o dispatch.cpp.o
// RUN: perf benchmark dispatch.cpp.o:dispatch_virtual --data.arg0=1000 --data.arg1='[0,1]' -m throughput -n virtual --json dispatch.cpp.virtual.json
// RUN: perf benchmark dispatch.cpp.o:dispatch_static --data.arg0=1000 --data.arg1='[0,1]' -m throughput -n static --json dispatch.cpp.static.json
// RUN: perf benchmark dispatch.cpp.o:dispatch_crtp --data.arg0=1000 --data.arg1='[0,1]' -m throughput -n crtp --json dispatch.cpp.crtp.json
// RUN: perf benchmark dispatch.cpp.o:dispatch_variant --data.arg0=1000 --data.arg1='[0,1]' -m throughput -n variant --json dispatch.cpp.variant.json
// RUN: perf benchmark dispatch.cpp.o:dispatch_switch --data.arg0=1000 --data.arg1='[0,1]' -m throughput -n switch --json dispatch.cpp.switch.json
// RUN: perf benchmark dispatch.cpp.o:'dispatch_table(long, long)' --data.arg0=1000 --data.arg1='[0,1]' -m throughput -n table --json dispatch.cpp.table.json
// RUN: perf benchmark dispatch.cpp.o:'dispatch_function(long, long)' --data.arg0=1000 --data.arg1='[0,1]' -m throughput -n function --json dispatch.cpp.function.json
// RUN: perf view -e duration_time/operations -g name --stat median -- dispatch.cpp.virtual.json dispatch.cpp.static.json dispatch.cpp.crtp.json dispatch.cpp.variant.json dispatch.cpp.switch.json dispatch.cpp.table.json dispatch.cpp.function.json
// RUN: perf compare --baseline virtual -e duration_time/operations -- dispatch.cpp.virtual.json dispatch.cpp.static.json
// RUN: perf analyze dispatch.cpp.o:dispatch_virtual -e index,assembly-intel,latency
// RUN: perf analyze dispatch.cpp.o:dispatch_static -e index,assembly-intel,latency
// TIP: analyze dispatch_static/crtp to see run() inlined; pin --branch=predictable for faster runs; try -m latency; dispatch_table keeps the static constexpr function table in read-only data; mark run() [[gnu::always_inline]] vs [[gnu::noinline]]

#include <array>
#include <cstdint>
#include <functional>
#include <variant>

struct Fast {
    [[nodiscard]] constexpr auto run(const std::int64_t value) const noexcept -> std::int64_t {
        return value * 3 + 1;
    }
};

struct Slow {
    [[nodiscard]] constexpr auto run(const std::int64_t value) const noexcept -> std::int64_t {
        return value * 7 + 3;
    }
};

struct Worker {
    virtual ~Worker() = default;
    [[nodiscard]] virtual auto run(std::int64_t value) const noexcept -> std::int64_t = 0;
};

struct VirtualFast final : Worker {
    [[nodiscard]] auto run(const std::int64_t value) const noexcept -> std::int64_t override {
        return value * 3 + 1;
    }
};

struct VirtualSlow final : Worker {
    [[nodiscard]] auto run(const std::int64_t value) const noexcept -> std::int64_t override {
        return value * 7 + 3;
    }
};

[[nodiscard]] auto dispatch_virtual(const std::int64_t value, const std::int64_t which) -> std::int64_t {
    const auto fast = VirtualFast{};
    const auto slow = VirtualSlow{};
    const Worker* worker = (which & 1) != 0 ? static_cast<const Worker*>(&slow) : &fast;
    return worker->run(value);
}

template <typename W>
[[nodiscard]] constexpr auto invoke(const W& worker, const std::int64_t value) noexcept -> std::int64_t {
    return worker.run(value);
}

[[nodiscard]] auto dispatch_static(const std::int64_t value, const std::int64_t which) -> std::int64_t {
    const auto fast = Fast{};
    const auto slow = Slow{};
    return (which & 1) != 0 ? invoke(slow, value) : invoke(fast, value);
}

template <typename Derived>
struct CrtpWorker {
    [[nodiscard]] constexpr auto run(const std::int64_t value) const noexcept -> std::int64_t {
        return static_cast<const Derived*>(this)->run_impl(value);
    }
};

struct CrtpFast final : CrtpWorker<CrtpFast> {
    [[nodiscard]] constexpr auto run_impl(const std::int64_t value) const noexcept -> std::int64_t {
        return value * 3 + 1;
    }
};

struct CrtpSlow final : CrtpWorker<CrtpSlow> {
    [[nodiscard]] constexpr auto run_impl(const std::int64_t value) const noexcept -> std::int64_t {
        return value * 7 + 3;
    }
};

[[nodiscard]] auto dispatch_crtp(const std::int64_t value, const std::int64_t which) -> std::int64_t {
    const auto fast = CrtpFast{};
    const auto slow = CrtpSlow{};
    return (which & 1) != 0 ? slow.run(value) : fast.run(value);
}

using WorkerVariant = std::variant<Fast, Slow>;

[[nodiscard]] auto dispatch_variant(const std::int64_t value, const std::int64_t which) -> std::int64_t {
    const auto worker = (which & 1) != 0 ? WorkerVariant{Slow{}} : WorkerVariant{Fast{}};
    return std::visit([value](const auto& operation) -> std::int64_t { return operation.run(value); }, worker);
}

[[nodiscard]] auto dispatch_switch(const std::int64_t value, const std::int64_t which) -> std::int64_t {
    switch (which & 1) {
        case 0: {
            return Fast{}.run(value);
        }
        case 1: {
            return Slow{}.run(value);
        }
        default: {
            return Fast{}.run(value);
        }
    }
}

[[nodiscard]] auto dispatch_table(const std::int64_t value, const std::int64_t which) -> std::int64_t {
    static constexpr auto table = std::array<std::int64_t (*)(std::int64_t), 2>{
        +[](const std::int64_t x) -> std::int64_t { return x * 3 + 1; },
        +[](const std::int64_t x) -> std::int64_t { return x * 7 + 3; },
    };
    return table[static_cast<std::size_t>(which & 1)](value);
}

[[nodiscard]] auto dispatch_function(const std::int64_t value, const std::int64_t which) -> std::int64_t {
    const auto workers = std::array<std::function<std::int64_t(std::int64_t)>, 2>{
        std::function<std::int64_t(std::int64_t)>{+[](const std::int64_t x) -> std::int64_t { return x * 3 + 1; }},
        std::function<std::int64_t(std::int64_t)>{+[](const std::int64_t x) -> std::int64_t { return x * 7 + 3; }},
    };
    return workers[static_cast<std::size_t>(which & 1)](value);
}
