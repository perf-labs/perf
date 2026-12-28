// The MIT License (MIT)
//
// Copyright (c) 2026 Kris Jusiak <kris@jusiak.net>
//
// Permission is hereby granted, free of charge, to any person obtaining a copy
// of this software and associated documentation files (the "Software"), to deal
// in the Software without restriction, including without limitation the rights
// to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
// copies of the Software, and to permit persons to whom the Software is
// furnished to do so, subject to the following conditions:
//
// The above copyright notice and this permission notice shall be included in all
// copies or substantial portions of the Software.
//
// THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
// IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
// FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
// AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
// LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
// OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
// SOFTWARE.

// REQUIRES: x86_64, gcc
// RUN: gcc -O3 -march=native -std=c2x -pthread -c linalg.c -o linalg.c.o
// RUN: gcc -O3 -march=native -std=c2x -fopenmp -fPIC -shared linalg.c -o linalg.omp.so
// RUN: perf benchmark linalg.c.o:dot_scalar --data.arg0=256 -m throughput -n scalar --icache=hot --itlb=hot --config.backend.samples=2 --config.backend.iterations=3 --json > linalg.c.dot_scalar.json
// RUN: perf benchmark linalg.c.o:dot_simd --data.arg0=256 -m throughput -n simd --icache=hot --itlb=hot --config.backend.samples=2 --config.backend.iterations=3 --json > linalg.c.dot_simd.json
// RUN: perf compare --baseline scalar -e duration_time/operations -- linalg.c.dot_scalar.json linalg.c.dot_simd.json
// RUN: perf benchmark linalg.c.o:matmul_ijk --data.arg0=96 -m latency -n ijk --icache=hot --itlb=hot --config.backend.samples=2 --config.backend.iterations=3 --json > linalg.c.ijk.json
// RUN: perf benchmark linalg.c.o:matmul_ikj --data.arg0=96 -m latency -n ikj --icache=hot --itlb=hot --config.backend.samples=2 --config.backend.iterations=3 --json > linalg.c.ikj.json
// RUN: perf compare --baseline ijk -e duration_time/operations -- linalg.c.ijk.json linalg.c.ikj.json
// RUN: perf view -e duration_time/operations -g name --stat median -- linalg.c.ijk.json linalg.c.ikj.json
// RUN: perf benchmark linalg.c.o:sum_serial --data.arg0=65536 --thread.affinity=none -m latency -n serial --icache=hot --itlb=hot --config.backend.samples=2 --config.backend.iterations=3 --json > linalg.c.serial.json
// RUN: perf benchmark linalg.omp.so:sum_omp --data.arg0=65536 --thread.affinity=none --branch=predictable --dcache=hot --dtlb=hot --icache=hot --itlb=hot -m latency -n omp --config.backend.iterations=10 --config.backend.samples=2 --json > linalg.c.omp.json
// RUN: perf view -e duration_time/operations -g name --stat median -- linalg.c.serial.json linalg.c.omp.json
// TIP: sweep --data.arg0='[64,96,128]'; [[gnu::vector_size(32)]] gives explicit SIMD; block matmul for large n; threads need --thread.affinity=none; OpenMP targets pin one config and iterations because libgomp is not fork-safe across perf probes

#include <stddef.h>
#include <threads.h>

typedef double v4df [[gnu::vector_size(32)]];

[[nodiscard]] double dot_scalar(long count) {
    if (count > 256) {
        count = 256;
    }
    double sum = 0.0;
    double x = 1.0;
    double y = 1.0;
    for (long i = 0; i < count; ++i) {
        sum += x * y;
        x += 1.0;
        y += 2.0;
    }
    return sum;
}

[[nodiscard]] double dot_ilp(long count) {
    if (count > 256) {
        count = 256;
    }
    double s0 = 0.0;
    double s1 = 0.0;
    double s2 = 0.0;
    double s3 = 0.0;
    double x = 1.0;
    double y = 1.0;
    long i = 0;
    for (; i + 3 < count; i += 4) {
        s0 += x * y;
        s1 += (x + 1.0) * (y + 2.0);
        s2 += (x + 2.0) * (y + 4.0);
        s3 += (x + 3.0) * (y + 6.0);
        x += 4.0;
        y += 8.0;
    }
    for (; i < count; ++i) {
        s0 += x * y;
        x += 1.0;
        y += 2.0;
    }
    return (s0 + s1) + (s2 + s3);
}

[[nodiscard]] double dot_simd(long count) {
    if (count > 256) {
        count = 256;
    }
    if (count < 4) {
        double sum = 0.0;
        for (long i = 0; i < count; ++i) {
            sum += (double)(i + 1) * (double)(2 * i + 1);
        }
        return sum;
    }
    v4df x = {1.0, 2.0, 3.0, 4.0};
    v4df y = {1.0, 3.0, 5.0, 7.0};
    const v4df step_x = {4.0, 4.0, 4.0, 4.0};
    const v4df step_y = {8.0, 8.0, 8.0, 8.0};
    v4df sum = {0.0, 0.0, 0.0, 0.0};
    long i = 0;
    for (; i + 3 < count; i += 4) {
        sum += x * y;
        x += step_x;
        y += step_y;
    }
    double result = (sum[0] + sum[1]) + (sum[2] + sum[3]);
    for (; i < count; ++i) {
        result += (double)(i + 1) * (double)(2 * i + 1);
    }
    return result;
}

[[nodiscard]] double matmul_ijk(long count) {
    if (count > 128) {
        count = 128;
    }
    if (count < 1) {
        return 0.0;
    }
    double a[128][128];
    double b[128][128];
    double c[128][128];
    for (long i = 0; i < count; ++i) {
        for (long j = 0; j < count; ++j) {
            a[i][j] = (double)(i + j + 1);
            b[i][j] = (double)(i * 2 + j + 1);
            c[i][j] = 0.0;
        }
    }
    for (long i = 0; i < count; ++i) {
        for (long j = 0; j < count; ++j) {
            double sum = 0.0;
            for (long k = 0; k < count; ++k) {
                sum += a[i][k] * b[k][j];
            }
            c[i][j] = sum;
        }
    }
    return c[count - 1][count - 1];
}

[[nodiscard]] double matmul_ikj(long count) {
    if (count > 128) {
        count = 128;
    }
    if (count < 1) {
        return 0.0;
    }
    double a[128][128];
    double b[128][128];
    double c[128][128];
    for (long i = 0; i < count; ++i) {
        for (long j = 0; j < count; ++j) {
            a[i][j] = (double)(i + j + 1);
            b[i][j] = (double)(i * 2 + j + 1);
            c[i][j] = 0.0;
        }
    }
    for (long i = 0; i < count; ++i) {
        for (long k = 0; k < count; ++k) {
            const double aik = a[i][k];
            for (long j = 0; j < count; ++j) {
                c[i][j] += aik * b[k][j];
            }
        }
    }
    return c[count - 1][count - 1];
}

[[nodiscard]] double matmul_omp(long count) {
    if (count > 128) {
        count = 128;
    }
    if (count < 1) {
        return 0.0;
    }
    double a[128][128];
    double b[128][128];
    double c[128][128];
    for (long i = 0; i < count; ++i) {
        for (long j = 0; j < count; ++j) {
            a[i][j] = (double)(i + j + 1);
            b[i][j] = (double)(i * 2 + j + 1);
            c[i][j] = 0.0;
        }
    }
    #pragma omp parallel for num_threads(4)
    for (long i = 0; i < count; ++i) {
        for (long k = 0; k < count; ++k) {
            const double aik = a[i][k];
            for (long j = 0; j < count; ++j) {
                c[i][j] += aik * b[k][j];
            }
        }
    }
    return c[count - 1][count - 1];
}

[[nodiscard]] static inline double term(const long index) {
    const double value = (double)index + 1.0;
    return value * value;
}

typedef struct {
    long begin;
    long end;
    double sum;
} task;

static int run_task(void* arg) {
    task* work = (task*)arg;
    const int passes = 4;
    double sum = 0.0;
    for (int pass = 0; pass < passes; ++pass) {
        for (long i = work->begin; i < work->end; ++i) {
            sum += term(i);
        }
    }
    work->sum = sum;
    return 0;
}

[[nodiscard]] double sum_serial(long count) {
    if (count > (1L << 20)) {
        count = 1L << 20;
    }
    const int passes = 4;
    double sum = 0.0;
    for (int pass = 0; pass < passes; ++pass) {
        for (long i = 0; i < count; ++i) {
            sum += term(i);
        }
    }
    return sum;
}

[[nodiscard]] double sum_parallel(long count) {
    if (count > (1L << 20)) {
        count = 1L << 20;
    }
    if (count < 1) {
        return 0.0;
    }
    const int workers = 4;
    thrd_t threads[workers];
    task tasks[workers];
    for (int t = 0; t < workers; ++t) {
        tasks[t] = (task){
            .begin = count * t / workers,
            .end = count * (t + 1) / workers,
            .sum = 0.0,
        };
        if (thrd_create(&threads[t], run_task, &tasks[t]) != thrd_success) {
            return 0.0;
        }
    }
    double sum = 0.0;
    for (int t = 0; t < workers; ++t) {
        int result = 0;
        thrd_join(threads[t], &result);
        sum += tasks[t].sum;
    }
    return sum;
}

[[nodiscard]] double sum_omp(long count) {
    if (count > (1L << 20)) {
        count = 1L << 20;
    }
    const int passes = 4;
    double sum = 0.0;
    for (int pass = 0; pass < passes; ++pass) {
        #pragma omp parallel for reduction(+ : sum) num_threads(4)
        for (long i = 0; i < count; ++i) {
            sum += term(i);
        }
    }
    return sum;
}
