#include <stdint.h>
#include <stdio.h>

static int heap_ok;
static int heap_bad;
static int stack_ok;
static int stack_bad;
static int stack_calls;

long heap_check(long *data, long count, long stride) {
    if (data != (long *)(uintptr_t)0x5200000000ULL) {
        heap_bad = 1;
        return 0;
    }
    if ((uint64_t)data[0] == 0x1122334455667788ULL) {
        heap_ok = 1;
    } else {
        heap_bad = 1;
    }
    return 0;
}

void heap_report(void) {
    if (heap_ok && !heap_bad) {
        fprintf(stderr, "HEAP_PIN_OK\n");
    } else if (heap_bad) {
        fprintf(stderr, "HEAP_PIN_BAD\n");
    }
}

long stack_check(long *data) {
    stack_calls++;
    if ((uint64_t)*data == 0x123456789abcdef0ULL) {
        stack_ok = 1;
    } else {
        stack_bad = 1;
    }
    return 0;
}

void stack_report(void) {
    if (stack_ok && !stack_bad) {
        fprintf(stderr, "STACK_PIN_OK\n");
    } else if (stack_bad && stack_calls > 1) {
        fprintf(stderr, "STACK_PIN_BAD\n");
    }
}

int main(void) { return 0; }
