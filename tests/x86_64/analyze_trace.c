__attribute__((noinline)) int analyze_trace_callee(int x) {
    return x + 1;
}

__attribute__((noinline)) int analyze_trace_caller(int x) {
    return analyze_trace_callee(x) + 2;
}

int main(void) {
    return analyze_trace_caller(3);
}
