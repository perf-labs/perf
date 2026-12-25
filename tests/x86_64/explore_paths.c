#include <string.h>

static long table[4] = {1, -2, 3, -4};

__attribute__((noinline)) int plain(int x) {
    return x + 1;
}

__attribute__((noinline)) int branchy(int x) {
    if (x > 0)
        return 1;
    return 2;
}

__attribute__((noinline)) int leaf(int x) {
    if (x == 0)
        return 10;
    if (x == 1)
        return 20;
    return 30;
}

__attribute__((noinline)) int middle(int x) {
    return leaf(x) + 1;
}

__attribute__((noinline)) int outer(int x) {
    return middle(x) + branchy(x);
}

__attribute__((noinline)) int mem_loop(int n) {
    long s = 0;
    for (int i = 0; i < n; i++) {
        if (table[i] > 0)
            s += table[i];
        else
            s -= table[i];
    }
    return (int)s;
}

__attribute__((noinline)) int mem_choose(long *p) {
    if (*p > 0)
        return 1;
    return 2;
}

__attribute__((noinline)) int mem_store(long *p, long v) {
    *p = v;
    if (*p > 0)
        return 1;
    return 2;
}

__attribute__((noinline)) int libc_branch(void) {
    if (strlen("hello") > 3)
        return 1;
    return 2;
}

__attribute__((noinline)) int libc_ptr(const char *s) {
    if (strchr(s, 'l'))
        return 1;
    return 2;
}

int main(int argc, char **argv) {
    if (argc > 1)
        return branchy(argc);
    return (int)strlen(argv[0]);
}
