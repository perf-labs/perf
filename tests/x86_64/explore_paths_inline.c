volatile int sink;

static inline __attribute__((always_inline)) int inline_step(int x) {
    if (x > 0) {
        sink = 1;
        return 1;
    }
    sink = 2;
    return 2;
}

__attribute__((noinline)) int inline_caller(int x) {
    return inline_step(x) + 3;
}

int main(void) {
    return inline_caller(1);
}
