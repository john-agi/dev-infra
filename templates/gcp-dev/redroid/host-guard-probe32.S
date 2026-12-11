/* Harmless i386 ABI checks; no libc/multilib dependency and no SysRq writes.
 * Filesystem-shutdown ioctl targets only an anonymous memfd. */
.section .text
.global _start
_start:
    mov $5, %eax
    mov $sysrq, %ebx
    mov $1, %ecx
    int $0x80
    cmp $-13, %eax
    je denied
    cmp $-1, %eax
    jne failed
denied:
    mov $356, %eax
    mov $memname, %ebx
    mov $1, %ecx
    int $0x80
    test %eax, %eax
    js failed
    mov %eax, %ebx
    mov $54, %eax
    mov $0x8004587d, %ecx
    mov $flags, %edx
    int $0x80
    cmp $-1, %eax
    jne failed
    mov $42, %eax
    mov $pipefds, %ebx
    int $0x80
    test %eax, %eax
    jne failed
    mov $54, %eax
    mov pipefds, %ebx
    mov $0x541b, %ecx
    mov $available, %edx
    int $0x80
    test %eax, %eax
    jne failed
    cmpl $0, available
    jne failed
    mov $4, %eax
    mov $1, %ebx
    mov $success, %ecx
    mov $success_len, %edx
    int $0x80
    xor %ebx, %ebx
    jmp done
failed:
    mov $1, %ebx
done:
    mov $1, %eax
    int $0x80
.section .rodata
sysrq: .asciz "/proc/sysrq-trigger"
memname: .asciz "redroid-guard-probe32"
success: .ascii "i386_sysrq_and_shutdown_denied_ordinary_ioctl_allowed=1\n"
.set success_len, .-success
.section .data
flags: .long 0
pipefds: .long 0, 0
available: .long -1
.section .note.GNU-stack,"",@progbits
