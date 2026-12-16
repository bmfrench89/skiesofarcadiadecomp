"""Android cross-compilation and static checks for native mods (L12g).

A native mod is built for ``android-arm64`` (``arm64-v8a``) or
``android-x86_64`` (``x86_64``) with llvm-mingw's clang against
``vendor/android-sysroot`` -- the same zero-NDK toolchain ``player_build.py``
and ``recompile.py`` use for ``libsoa_game.so``.

Because ``vendor/android-sysroot`` intentionally carries only the pinned
headers and CRT objects needed by the translated game library (guarded by
``tests/test_android_sysroot.py``), this module materializes clean-room,
bionic-LP64-compatible C17 mod headers (``-idirafter``) and ``LIBC``-versioned
stub DSOs (``libc.so``, ``libm.so``, ``libdl.so``) into ``build/modkit/``.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from soa import elfcheck, modkit, seam, toolchain

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / "runtime"
DEFAULT_CACHE = ROOT / "build" / "modkit"

# What crtbegin_so.o and clang may import from bionic libc.so at runtime,
# plus standard C17/POSIX functions exposed by our compatibility headers.
# Checked against vendor/android-sysroot-src/libc/libc.map.txt (LIBC).
CRT_IMPORTS = frozenset(
    {
        "__cxa_atexit",
        "__cxa_finalize",
        "__register_atfork",
        "__stack_chk_fail",
    }
)

LIBC_OBJECTS = frozenset({"stdin", "stdout", "stderr"})

LIBC_FUNCTIONS = frozenset(
    {
        "__ctype_get_mb_cur_max",
        "__errno",
        "_Exit",
        "_longjmp",
        "_setjmp",
        "abort",
        "abs",
        "asprintf",
        "atof",
        "atoi",
        "atol",
        "atoll",
        "bsearch",
        "calloc",
        "clearerr",
        "div",
        "exit",
        "fclose",
        "feof",
        "ferror",
        "fflush",
        "ffs",
        "fgetc",
        "fgetpos",
        "fgets",
        "fopen",
        "fprintf",
        "fputc",
        "fputs",
        "fread",
        "free",
        "freopen",
        "fscanf",
        "fseek",
        "fseeko",
        "fsetpos",
        "ftell",
        "ftello",
        "fwrite",
        "getc",
        "getchar",
        "getenv",
        "imaxabs",
        "imaxdiv",
        "isalnum",
        "isalpha",
        "isblank",
        "iscntrl",
        "isdigit",
        "isgraph",
        "islower",
        "isprint",
        "ispunct",
        "isspace",
        "isupper",
        "isxdigit",
        "labs",
        "ldexp",
        "ldiv",
        "llabs",
        "lldiv",
        "longjmp",
        "malloc",
        "mbstowcs",
        "mbtowc",
        "memchr",
        "memcmp",
        "memcpy",
        "memmem",
        "memmove",
        "memset",
        "perror",
        "printf",
        "putc",
        "putchar",
        "puts",
        "qsort",
        "rand",
        "realloc",
        "remove",
        "rename",
        "rewind",
        "scanf",
        "setbuf",
        "setenv",
        "setjmp",
        "setvbuf",
        "snprintf",
        "sprintf",
        "srand",
        "sscanf",
        "stpcpy",
        "strcasecmp",
        "strcat",
        "strchr",
        "strcmp",
        "strcoll",
        "strcpy",
        "strcspn",
        "strdup",
        "strerror",
        "strlcat",
        "strlcpy",
        "strlen",
        "strncasecmp",
        "strncat",
        "strncmp",
        "strncpy",
        "strndup",
        "strpbrk",
        "strrchr",
        "strspn",
        "strstr",
        "strtod",
        "strtof",
        "strtoimax",
        "strtok",
        "strtok_r",
        "strtol",
        "strtold",
        "strtoll",
        "strtoul",
        "strtoull",
        "strtoumax",
        "strxfrm",
        "system",
        "tmpfile",
        "tolower",
        "toupper",
        "ungetc",
        "unsetenv",
        "vasprintf",
        "vfprintf",
        "vfscanf",
        "vprintf",
        "vscanf",
        "vsnprintf",
        "vsprintf",
        "vsscanf",
        "wcstombs",
        "wctomb",
    }
)

# Checked against vendor/android-sysroot-src/libm/libm.map.txt (LIBC).
LIBM_FUNCTIONS = frozenset(
    {
        "acos",
        "acosf",
        "asin",
        "asinf",
        "atan",
        "atan2",
        "atan2f",
        "atanf",
        "ceil",
        "ceilf",
        "copysign",
        "copysignf",
        "cos",
        "cosf",
        "cosh",
        "coshf",
        "exp",
        "exp2",
        "exp2f",
        "expf",
        "fabs",
        "fabsf",
        "floor",
        "floorf",
        "fma",
        "fmaf",
        "fmax",
        "fmaxf",
        "fmin",
        "fminf",
        "fmod",
        "fmodf",
        "frexp",
        "frexpf",
        "hypot",
        "hypotf",
        "ldexpf",
        "ldexpl",
        "llround",
        "llroundf",
        "log",
        "log10",
        "log10f",
        "log2",
        "log2f",
        "logf",
        "lround",
        "lroundf",
        "modf",
        "modff",
        "nearbyint",
        "nearbyintf",
        "pow",
        "powf",
        "rint",
        "rintf",
        "round",
        "roundf",
        "sin",
        "sinf",
        "sinh",
        "sinhf",
        "sqrt",
        "sqrtf",
        "tan",
        "tanf",
        "tanh",
        "tanhf",
        "trunc",
        "truncf",
    }
)

ALLOWED_IMPORTS = CRT_IMPORTS | LIBC_OBJECTS | LIBC_FUNCTIONS | LIBM_FUNCTIONS


@dataclass(frozen=True)
class AndroidTarget:
    name: str
    abi: str
    profile: toolchain.Profile
    machine: int


TARGETS: dict[str, AndroidTarget] = {
    "android-arm64": AndroidTarget(
        "android-arm64", "arm64-v8a", toolchain.ANDROID_ARM64, elfcheck.EM_AARCH64
    ),
    "android-x86_64": AndroidTarget(
        "android-x86_64", "x86_64", toolchain.ANDROID_X86_64, elfcheck.EM_X86_64
    ),
}

ANDROID_TARGET_NAMES = tuple(TARGETS.keys())
VALID_TARGETS = ("host", *ANDROID_TARGET_NAMES, "android", "all")

# Clean-room C17 mod headers layered via -idirafter behind vendor/android-sysroot.
_HEADERS: dict[str, str] = {
    "stdio.h": """\
/* Clean-room bionic LP64 compatibility header for native SOA mods. */
#ifndef _SOA_ANDROID_MOD_STDIO_H
#define _SOA_ANDROID_MOD_STDIO_H

#include <stdarg.h>
#include <stddef.h>
#include <sys/types.h>

#ifndef NULL
#define NULL ((void*)0)
#endif

#define EOF (-1)
#define BUFSIZ 1024
#define FILENAME_MAX 4096
#define FOPEN_MAX 20
#define L_tmpnam 4096
#define TMP_MAX 308915776

#define _IOFBF 0
#define _IOLBF 1
#define _IONBF 2

#define SEEK_SET 0
#define SEEK_CUR 1
#define SEEK_END 2

typedef struct __sFILE FILE;
typedef off_t fpos_t;

extern FILE* stdin;
extern FILE* stdout;
extern FILE* stderr;

int remove(const char* filename);
int rename(const char* oldpath, const char* newpath);
FILE* tmpfile(void);
int fclose(FILE* stream);
int fflush(FILE* stream);
FILE* fopen(const char* pathname, const char* mode);
FILE* freopen(const char* pathname, const char* mode, FILE* stream);
void setbuf(FILE* stream, char* buf);
int setvbuf(FILE* stream, char* buf, int mode, size_t size);

__attribute__((__format__(printf, 2, 3))) int fprintf(FILE* stream, const char* format, ...);
__attribute__((__format__(printf, 1, 2))) int printf(const char* format, ...);
__attribute__((__format__(printf, 2, 3))) int sprintf(char* str, const char* format, ...);
__attribute__((__format__(printf, 3, 4))) int snprintf(char* str, size_t size, const char* format, ...);
__attribute__((__format__(printf, 2, 0))) int vfprintf(FILE* stream, const char* format, va_list ap);
__attribute__((__format__(printf, 1, 0))) int vprintf(const char* format, va_list ap);
__attribute__((__format__(printf, 2, 0))) int vsprintf(char* str, const char* format, va_list ap);
__attribute__((__format__(printf, 3, 0))) int vsnprintf(char* str, size_t size, const char* format, va_list ap);
__attribute__((__format__(printf, 2, 3))) int asprintf(char** strp, const char* fmt, ...);
__attribute__((__format__(printf, 2, 0))) int vasprintf(char** strp, const char* fmt, va_list ap);

__attribute__((__format__(scanf, 2, 3))) int fscanf(FILE* stream, const char* format, ...);
__attribute__((__format__(scanf, 1, 2))) int scanf(const char* format, ...);
__attribute__((__format__(scanf, 2, 3))) int sscanf(const char* str, const char* format, ...);
__attribute__((__format__(scanf, 2, 0))) int vfscanf(FILE* stream, const char* format, va_list ap);
__attribute__((__format__(scanf, 1, 0))) int vscanf(const char* format, va_list ap);
__attribute__((__format__(scanf, 2, 0))) int vsscanf(const char* str, const char* format, va_list ap);

int fgetc(FILE* stream);
char* fgets(char* s, int size, FILE* stream);
int fputc(int c, FILE* stream);
int fputs(const char* s, FILE* stream);
int getc(FILE* stream);
int getchar(void);
int putc(int c, FILE* stream);
int putchar(int c);
int puts(const char* s);
int ungetc(int c, FILE* stream);

size_t fread(void* ptr, size_t size, size_t nmemb, FILE* stream);
size_t fwrite(const void* ptr, size_t size, size_t nmemb, FILE* stream);

int fgetpos(FILE* stream, fpos_t* pos);
int fseek(FILE* stream, long offset, int whence);
int fsetpos(FILE* stream, const fpos_t* pos);
long ftell(FILE* stream);
int fseeko(FILE* stream, off_t offset, int whence);
off_t ftello(FILE* stream);
void rewind(FILE* stream);

void clearerr(FILE* stream);
int feof(FILE* stream);
int ferror(FILE* stream);
void perror(const char* s);

#endif
""",
    "stdlib.h": """\
/* Clean-room bionic LP64 compatibility header for native SOA mods. */
#ifndef _SOA_ANDROID_MOD_STDLIB_H
#define _SOA_ANDROID_MOD_STDLIB_H

#include <stddef.h>
#include <stdint.h>

#ifndef NULL
#define NULL ((void*)0)
#endif

#define EXIT_SUCCESS 0
#define EXIT_FAILURE 1
#define RAND_MAX 0x7fffffff

size_t __ctype_get_mb_cur_max(void);
#define MB_CUR_MAX (__ctype_get_mb_cur_max())

typedef struct {
    int quot;
    int rem;
} div_t;

typedef struct {
    long quot;
    long rem;
} ldiv_t;

typedef struct {
    long long quot;
    long long rem;
} lldiv_t;

double atof(const char* nptr);
int atoi(const char* nptr);
long atol(const char* nptr);
long long atoll(const char* nptr);
double strtod(const char* nptr, char** endptr);
float strtof(const char* nptr, char** endptr);
long double strtold(const char* nptr, char** endptr);
long strtol(const char* nptr, char** endptr, int base);
long long strtoll(const char* nptr, char** endptr, int base);
unsigned long strtoul(const char* nptr, char** endptr, int base);
unsigned long long strtoull(const char* nptr, char** endptr, int base);

int rand(void);
void srand(unsigned int seed);

void* calloc(size_t nmemb, size_t size);
void free(void* ptr);
void* malloc(size_t size);
void* realloc(void* ptr, size_t size);

__attribute__((__noreturn__)) void abort(void);
int atexit(void (*func)(void));
__attribute__((__noreturn__)) void exit(int status);
__attribute__((__noreturn__)) void _Exit(int status);

char* getenv(const char* name);
int setenv(const char* name, const char* value, int overwrite);
int unsetenv(const char* name);
int system(const char* command);

void* bsearch(const void* key, const void* base, size_t nmemb, size_t size,
              int (*compar)(const void*, const void*));
void qsort(void* base, size_t nmemb, size_t size,
           int (*compar)(const void*, const void*));

int abs(int j);
long labs(long j);
long long llabs(long long j);
div_t div(int numer, int denom);
ldiv_t ldiv(long numer, long denom);
lldiv_t lldiv(long long numer, long long denom);

int mbtowc(wchar_t* pwc, const char* s, size_t n);
int wctomb(char* s, wchar_t wc);
size_t mbstowcs(wchar_t* dest, const char* src, size_t n);
size_t wcstombs(char* dest, const wchar_t* src, size_t n);

#endif
""",
    "ctype.h": """\
/* Clean-room bionic compatibility header for native SOA mods. */
#ifndef _SOA_ANDROID_MOD_CTYPE_H
#define _SOA_ANDROID_MOD_CTYPE_H

int isalnum(int c);
int isalpha(int c);
int isblank(int c);
int iscntrl(int c);
int isdigit(int c);
int isgraph(int c);
int islower(int c);
int isprint(int c);
int ispunct(int c);
int isspace(int c);
int isupper(int c);
int isxdigit(int c);
int tolower(int c);
int toupper(int c);

#endif
""",
    "errno.h": """\
/* Clean-room bionic LP64 compatibility header for native SOA mods. */
#ifndef _SOA_ANDROID_MOD_ERRNO_H
#define _SOA_ANDROID_MOD_ERRNO_H

extern int* __errno(void) __attribute__((__const__));
#define errno (*__errno())

#define EPERM 1
#define ENOENT 2
#define ESRCH 3
#define EINTR 4
#define EIO 5
#define ENXIO 6
#define E2BIG 7
#define ENOEXEC 8
#define EBADF 9
#define ECHILD 10
#define EAGAIN 11
#define ENOMEM 12
#define EACCES 13
#define EFAULT 14
#define EBUSY 16
#define EEXIST 17
#define EXDEV 18
#define ENODEV 19
#define ENOTDIR 20
#define EISDIR 21
#define EINVAL 22
#define ENFILE 23
#define EMFILE 24
#define ENOTTY 25
#define EFBIG 27
#define ENOSPC 28
#define ESPIPE 29
#define EROFS 30
#define EMLINK 31
#define EPIPE 32
#define EDOM 33
#define ERANGE 34
#define EDEADLK 35
#define ENAMETOOLONG 36
#define ENOSYS 38
#define ENOTEMPTY 39
#define ELOOP 40
#define EWOULDBLOCK EAGAIN
#define EILSEQ 84
#define EOVERFLOW 75

#endif
""",
    "inttypes.h": """\
/* Clean-room bionic LP64 compatibility header matching sysroot stdint.h. */
#ifndef _SOA_ANDROID_MOD_INTTYPES_H
#define _SOA_ANDROID_MOD_INTTYPES_H

#include <stdint.h>

#if defined(__LP64__)
#define __SOA_PRI64 "l"
#define __SOA_PRIPTR "l"
#else
#define __SOA_PRI64 "ll"
#define __SOA_PRIPTR ""
#endif

#define PRId8 "d"
#define PRId16 "d"
#define PRId32 "d"
#define PRId64 __SOA_PRI64 "d"
#define PRIdPTR __SOA_PRIPTR "d"
#define PRIdMAX __SOA_PRI64 "d"

#define PRIi8 "i"
#define PRIi16 "i"
#define PRIi32 "i"
#define PRIi64 __SOA_PRI64 "i"
#define PRIiPTR __SOA_PRIPTR "i"
#define PRIiMAX __SOA_PRI64 "i"

#define PRIo8 "o"
#define PRIo16 "o"
#define PRIo32 "o"
#define PRIo64 __SOA_PRI64 "o"
#define PRIoPTR __SOA_PRIPTR "o"
#define PRIoMAX __SOA_PRI64 "o"

#define PRIu8 "u"
#define PRIu16 "u"
#define PRIu32 "u"
#define PRIu64 __SOA_PRI64 "u"
#define PRIuPTR __SOA_PRIPTR "u"
#define PRIuMAX __SOA_PRI64 "u"

#define PRIx8 "x"
#define PRIx16 "x"
#define PRIx32 "x"
#define PRIx64 __SOA_PRI64 "x"
#define PRIxPTR __SOA_PRIPTR "x"
#define PRIxMAX __SOA_PRI64 "x"

#define PRIX8 "X"
#define PRIX16 "X"
#define PRIX32 "X"
#define PRIX64 __SOA_PRI64 "X"
#define PRIXPTR __SOA_PRIPTR "X"
#define PRIXMAX __SOA_PRI64 "X"

#define SCNd8 "hhd"
#define SCNd16 "hd"
#define SCNd32 "d"
#define SCNd64 __SOA_PRI64 "d"
#define SCNdPTR __SOA_PRIPTR "d"
#define SCNdMAX __SOA_PRI64 "d"

#define SCNi8 "hhi"
#define SCNi16 "hi"
#define SCNi32 "i"
#define SCNi64 __SOA_PRI64 "i"
#define SCNiPTR __SOA_PRIPTR "i"
#define SCNiMAX __SOA_PRI64 "i"

#define SCNo8 "hho"
#define SCNo16 "ho"
#define SCNo32 "o"
#define SCNo64 __SOA_PRI64 "o"
#define SCNoPTR __SOA_PRIPTR "o"
#define SCNoMAX __SOA_PRI64 "o"

#define SCNu8 "hhu"
#define SCNu16 "hu"
#define SCNu32 "u"
#define SCNu64 __SOA_PRI64 "u"
#define SCNuPTR __SOA_PRIPTR "u"
#define SCNuMAX __SOA_PRI64 "u"

#define SCNx8 "hhx"
#define SCNx16 "hx"
#define SCNx32 "x"
#define SCNx64 __SOA_PRI64 "x"
#define SCNxPTR __SOA_PRIPTR "x"
#define SCNxMAX __SOA_PRI64 "x"

typedef struct {
    intmax_t quot;
    intmax_t rem;
} imaxdiv_t;

intmax_t imaxabs(intmax_t j);
imaxdiv_t imaxdiv(intmax_t numer, intmax_t denom);
intmax_t strtoimax(const char* nptr, char** endptr, int base);
uintmax_t strtoumax(const char* nptr, char** endptr, int base);

#endif
""",
}

# ---- Target parsing & preflight --------------------------------------------


def parse_targets(raw: list[str] | None) -> list[str]:
    """Parse ``--target`` arguments into an ordered, deduplicated list.

    Accepts ``host``, ``android-arm64``, ``android-x86_64``, ``android``
    (both Android ABIs), ``all`` (host plus both Android ABIs), comma-separated
    forms, and repeated flags. Defaults to ``["host"]``.
    """
    if not raw:
        return ["host"]
    out: list[str] = []
    for item in raw:
        pieces = [p.strip() for p in item.split(",")]
        if not item.strip() or any(not p for p in pieces):
            raise ValueError(
                f"empty target in {item!r}; expected one of: {', '.join(VALID_TARGETS)}"
            )
        for tok in pieces:
            if tok == "host":
                out.append("host")
            elif tok == "android":
                out.extend(ANDROID_TARGET_NAMES)
            elif tok == "all":
                out.append("host")
                out.extend(ANDROID_TARGET_NAMES)
            elif tok in TARGETS:
                out.append(tok)
            else:
                raise ValueError(
                    f"unknown target {tok!r}; expected one of: {', '.join(VALID_TARGETS)}"
                )
    return list(dict.fromkeys(out))


def preflight_problem(target: AndroidTarget | None = None) -> str | None:
    """Why an Android mod build cannot run here, or None if ready."""
    prof = target.profile if target is not None else toolchain.ANDROID_ARM64
    clang = toolchain.compiler_path(prof)
    if clang is None:
        places = "\n".join(f"  {p}" for p in toolchain.android_places())
        return (
            f"{prof.name}: no compiler or no Android sysroot here, so nothing was built\n"
            "Android mods are built with llvm-mingw's clang against vendor/android-sysroot; "
            f"looked in:\n{places}\n"
            "(python tools/fetch_mingw.py and python tools/fetch_android_sysroot.py)"
        )
    problem = toolchain.mingw_identity_problem(clang)
    if problem:
        return f"{problem}: python tools/fetch_mingw.py fetches it"
    sysroot = toolchain.android_sysroot()
    default_sysroot = ROOT / "vendor" / "android-sysroot"
    if sysroot is not None and sysroot.resolve() == default_sysroot.resolve():
        import fetch_android_sysroot

        bad = fetch_android_sysroot.verify(ROOT / "vendor")
        if bad:
            return (
                f"vendor/android-sysroot is incomplete or modified ({bad[0]}): "
                "run `python tools/fetch_android_sysroot.py`"
            )
    return None


# ---- Compatibility headers & bionic stubs ----------------------------------


def _write_if_changed(path: Path, text: str) -> None:
    if path.is_file():
        try:
            if path.read_text(encoding="utf-8") == text:
                return
        except OSError:
            pass
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def ensure_include_dir(cache_dir: Path = DEFAULT_CACHE) -> Path:
    """Materialize clean-room C17 headers for Android mods in cache_dir."""
    inc = cache_dir / "android-include"
    for name, body in _HEADERS.items():
        _write_if_changed(inc / name, body)
    return inc


def _stub_sources() -> dict[str, tuple[str, str]]:
    """Stub C sources and LIBC version scripts for libc.so, libm.so, libdl.so."""
    libc_lines = [
        "/* Generated by tools/soa/android_mods.py for Android mod linking. */",
        *(f"void* {sym};" for sym in sorted(LIBC_OBJECTS)),
        *(f"void {sym}(void) {{}}" for sym in sorted(CRT_IMPORTS | LIBC_FUNCTIONS)),
    ]
    libc_syms = sorted(CRT_IMPORTS | LIBC_OBJECTS | LIBC_FUNCTIONS)
    libm_syms = sorted(LIBM_FUNCTIONS)
    libm_lines = [
        "/* Generated by tools/soa/android_mods.py for Android mod linking. */",
        *(f"void {sym}(void) {{}}" for sym in libm_syms),
    ]
    libdl_lines = [
        "/* Generated by tools/soa/android_mods.py for Android mod linking. */",
        "typedef int _soa_unused_dl;",
    ]
    return {
        "libc.so": ("\n".join(libc_lines) + "\n", seam.stub_version_script(libc_syms)),
        "libm.so": ("\n".join(libm_lines) + "\n", seam.stub_version_script(libm_syms)),
        "libdl.so": ("\n".join(libdl_lines) + "\n", seam.stub_version_script(())),
    }


def ensure_stubs(target: AndroidTarget, cache_dir: Path = DEFAULT_CACHE) -> Path:
    """Build or reuse cached bionic-versioned stub DSOs for `target`."""
    stub_dir = cache_dir / target.name / "stub"
    stub_dir.mkdir(parents=True, exist_ok=True)
    specs = _stub_sources()
    stamp_hash = hashlib.sha256()
    stamp_hash.update((toolchain.compiler_id(target.profile) or "").encode("utf-8"))
    stamp_hash.update(b"\0")
    stamp_hash.update(str(toolchain.android_sysroot() or "").encode("utf-8"))
    for soname, (c_src, vers) in sorted(specs.items()):
        stamp_hash.update(soname.encode("utf-8"))
        stamp_hash.update(c_src.encode("utf-8"))
        stamp_hash.update(vers.encode("utf-8"))
    want_stamp = stamp_hash.hexdigest()
    stamp_path = stub_dir / ".stub-stamp.txt"
    sos_exist = all((stub_dir / soname).is_file() for soname in specs)
    if (
        sos_exist
        and stamp_path.is_file()
        and stamp_path.read_text(encoding="utf-8").strip() == want_stamp
    ):
        return stub_dir

    # Use -Xlinker --version-script=<path> so spaces or commas in stub_dir
    # are passed verbatim to lld instead of split by -Wl,.
    for soname, (c_src, vers) in specs.items():
        base = soname.removesuffix(".so")
        c_file = stub_dir / f"{base}.c"
        vers_file = stub_dir / f"{base}.vers"
        _write_if_changed(c_file, c_src)
        _write_if_changed(vers_file, vers)
        out_so = stub_dir / soname
        proc = toolchain.cc(
            [
                target.profile.cflags[0],
                "-shared",
                "-nostdlib",
                f"/Fe{out_so}",
                str(c_file),
                f"-Wl,-soname,{soname}",
                "-Xlinker",
                f"--version-script={vers_file}",
            ],
            stub_dir,
            target.profile,
        )
        if proc.returncode != 0:
            raise modkit.BuildError((proc.stdout or "") + (proc.stderr or ""))
    stamp_path.write_text(want_stamp + "\n", encoding="utf-8")
    return stub_dir


# ---- Build & ELF / manifest validation -------------------------------------


def lib_path(base_dir: Path, target: AndroidTarget) -> Path:
    """Output path for a native Android mod under `base_dir`."""
    return base_dir / "android" / target.abi / "mod.so"


def build_library(
    out_base: Path,
    source: Path,
    target: AndroidTarget,
    *defines: str,
    include: Path = RUNTIME,
    out_lib: Path | None = None,
    cache_dir: Path = DEFAULT_CACHE,
) -> Path:
    """Cross-compile `source` into an Android mod shared library (.so)."""
    dest = (out_lib if out_lib is not None else lib_path(out_base, target)).resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)
    inc_dir = ensure_include_dir(cache_dir).resolve()
    stub_dir = ensure_stubs(target, cache_dir).resolve()
    src = source.resolve()
    inc = include.resolve()
    proc = toolchain.cc(
        [
            *target.profile.cflags,
            "-shared",
            f"-ffile-prefix-map={src.parent}=.",
            f"-ffile-prefix-map={inc}=runtime",
            "/I",
            str(inc),
            "-idirafter",
            str(inc_dir),
            *(f"/D{d}" for d in defines),
            str(src),
            f"/Fe{dest}",
            "-Wl,-soname,mod.so",
            "-Wl,-z,max-page-size=16384",
            "-Wl,--no-undefined",
            "-Wl,--as-needed",
            f"-L{stub_dir}",
            *target.profile.linker,
        ],
        dest.parent,
        target.profile,
    )
    if proc.returncode != 0:
        raise modkit.BuildError((proc.stdout or "") + (proc.stderr or ""))
    return dest


def android_library_problems(
    lib: Path, target: AndroidTarget, *, name: str | None = None
) -> list[str]:
    """Static checks on an Android mod ``.so``, analogous to ``elfcheck.problems``."""
    shown = str(lib) if name is None else name
    try:
        elf = elfcheck.read(lib, name=name)
    except elfcheck.NotElf as exc:
        pe_kind = modkit.library_machine(lib.read_bytes()) if lib.is_file() else None
        if pe_kind is not None:
            return [
                f"{shown} is a Windows PE binary ({pe_kind}), not an Android ELF library for {target.name}"
            ]
        return [str(exc)]

    if elf.machine != target.machine:
        got = elfcheck.MACHINES.get(elf.machine, f"machine {elf.machine}")
        want = elfcheck.MACHINES[target.machine]
        return [f"{shown} was built for {got}, not {target.name} ({want})"]
    if not elf.wide:
        return [f"{shown} is not a 64-bit little-endian ELF library"]
    if elf.type != 3:
        return [f"{shown} is not a shared object (ELF type {elf.type}, expected ET_DYN)"]
    if elf.damage == "headers":
        return [f"{shown} is damaged: its headers are not where it says"]

    out: list[str] = []
    for align in elf.load_aligns:
        if align < elfcheck.MIN_ALIGN:
            out.append(
                f"{shown} was built for {align}-byte pages, and Android requires {elfcheck.MIN_ALIGN}-byte alignment"
            )
            break
    if elf.damage == "names":
        return [*out, f"{shown} is damaged: its section-name table is invalid"]
    if elf.damage == "symbols":
        return [*out, f"{shown} has no dynamic symbols"]
    if elf.textrel:
        out.append(f"{shown} has text relocations (DT_TEXTREL), which Android refuses to load")
    for dep in elf.needed:
        kind = elfcheck._c_library(dep)
        if kind == 1:
            out.append(f"{shown} was built for Linux (needs {dep}), not Android bionic")
        elif not kind:
            out.append(f"{shown} needs {dep}, which Android mods cannot depend on")
    if "soa_mod_init" not in elf.exports:
        out.append(f"{shown} exports no soa_mod_init")
    for sym, weak in elf.imports:
        if not weak and sym not in ALLOWED_IMPORTS:
            out.append(f"{shown} imports unsupported symbol {sym}")
    return out


# ---- mod.ini static validation (mirrors runtime/mod.c) --------------------

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,62}$")
_VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.+-]{0,30}$")
_CLAIM_NAME_RE = re.compile(r"^[a-z0-9._-]{1,47}$")
_OPT_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,30}$")
_WORD_RE = re.compile(r"^[A-Za-z0-9._+-]+$")
_OPTION_TYPES = frozenset({"int", "bool", "enum", "string", "seed"})


def mod_api_version(header: Path = RUNTIME / "soa_mod.h") -> int:
    """Read ``SOA_MOD_API_VERSION`` from ``runtime/soa_mod.h``."""
    m = re.search(r"^#define\s+SOA_MOD_API_VERSION\s+(\d+)u?\b", header.read_text("utf-8"), re.M)
    if not m:
        raise ValueError(f"{header}: missing SOA_MOD_API_VERSION")
    return int(m.group(1))


def _parse_int32(tok: str) -> int | None:
    body = tok[1:] if tok.startswith("-") else tok
    if not body or len(body) > 10 or (body[0] == "0" and (len(body) > 1 or tok.startswith("-"))):
        return None
    if not body.isdigit():
        return None
    val = int(tok, 10)
    return val if -(1 << 31) <= val <= (1 << 31) - 1 else None


def _parse_u32(tok: str) -> int | None:
    if tok.startswith("0x") and len(tok) > 2:
        if len(tok) > 10 or any(c not in "0123456789abcdefABCDEF" for c in tok[2:]):
            return None
        return int(tok[2:], 16)
    if not tok or len(tok) > 10 or (tok[0] == "0" and len(tok) > 1) or not tok.isdigit():
        return None
    val = int(tok, 10)
    return val if val <= 0xFFFFFFFF else None


def _validate_option(
    line_no: int, path: Path, val: str, seen_opts: set[str], out: list[str]
) -> None:
    toks = val.split()
    if len(toks) < 3:
        out.append(f"{path}:{line_no}: option must be `NAME TYPE [DOMAIN] DEFAULT`")
        return
    name, otype = toks[0], toks[1]
    if not _OPT_NAME_RE.match(name):
        out.append(f"{path}:{line_no}: option `{name}` has invalid name")
        return
    if name in seen_opts:
        out.append(f"{path}:{line_no}: option `{name}` is declared twice")
        return
    if len(seen_opts) >= 16:
        out.append(f"{path}:{line_no}: more than 16 options; option `{name}` is one too many")
        return
    if otype not in _OPTION_TYPES:
        out.append(f"{path}:{line_no}: `{otype}` is not an option type")
        return
    want = 4 if otype in ("int", "enum") else 3
    if len(toks) != want:
        out.append(f"{path}:{line_no}: option `{name}` expects {want} fields, got {len(toks)}")
        return
    default = toks[want - 1]
    if otype == "int":
        lo_s, sep, hi_s = toks[2].partition("..")
        lo = _parse_int32(lo_s) if sep else None
        hi = _parse_int32(hi_s) if sep else None
        dval = _parse_int32(default)
        if lo is None or hi is None or lo > hi:
            out.append(f"{path}:{line_no}: option `{name}`: invalid range `{toks[2]}`")
            return
        if dval is None or not (lo <= dval <= hi):
            out.append(f"{path}:{line_no}: option `{name}`: default `{default}` out of range")
            return
    elif otype == "bool":
        if default not in ("0", "1"):
            out.append(f"{path}:{line_no}: option `{name}`: default `{default}` must be 0 or 1")
            return
    elif otype == "enum":
        choices = toks[2].split("|")
        if (
            len(toks[2]) >= 128
            or len(choices) > 16
            or len(set(choices)) != len(choices)
            or any(not (1 <= len(c) <= 31 and _WORD_RE.match(c)) for c in choices)
        ):
            out.append(f"{path}:{line_no}: option `{name}`: invalid enum list `{toks[2]}`")
            return
        if default not in choices:
            out.append(f"{path}:{line_no}: option `{name}`: default `{default}` not in `{toks[2]}`")
            return
    elif otype == "string":
        if not (1 <= len(default) <= 63 and _WORD_RE.match(default)):
            out.append(f"{path}:{line_no}: option `{name}`: invalid string default `{default}`")
            return
    elif _parse_u32(default) is None:
        out.append(f"{path}:{line_no}: option `{name}`: invalid seed default `{default}`")
        return
    seen_opts.add(name)


def ini_problems(
    ini_path: Path, expected_dol_sha1: str, *, max_api: int | None = None
) -> list[str]:
    """Validate ``mod.ini`` against ``runtime/mod.c`` manifest rules."""
    if max_api is None:
        max_api = mod_api_version()
    out: list[str] = []
    manifest = 1
    have_manifest = False
    v2_key: str | None = None
    mod_id = ""
    version = ""
    name = ""
    have_api = False
    have_sha = False
    seen_opts: set[str] = set()
    claims = 0
    raw = ini_path.read_text(encoding="utf-8", errors="replace")
    expected = expected_dol_sha1.lower()

    for line_no, full_line in enumerate(raw.splitlines(), 1):
        if len(full_line.encode("utf-8")) > 511:
            out.append(f"{ini_path}:{line_no}: a line longer than 511 characters")
            continue
        clean = full_line.split("#", 1)[0]
        if "=" not in clean:
            if clean.strip():
                out.append(f"{ini_path}:{line_no}: `{clean.strip()}` is not `key = value`")
            continue
        left, right = clean.split("=", 1)
        left_toks = left.split()
        if len(left_toks) != 1:
            out.append(f"{ini_path}:{line_no}: a key is one word")
            continue
        key = left_toks[0]
        val = right.strip(" \t\r")
        if key == "name":
            name = val
        elif key == "manifest":
            have_manifest = True
            if val in ("1", "2"):
                manifest = int(val)
            else:
                out.append(f"{ini_path}:{line_no}: manifest = {val}, expected 1 or 2")
        elif key == "id":
            v2_key = v2_key or "id"
            if not _ID_RE.match(val):
                out.append(f"{ini_path}:{line_no}: id = {val} is not a valid id")
            elif val.startswith("soa."):
                out.append(f"{ini_path}:{line_no}: id = {val} cannot begin with `soa.`")
            else:
                mod_id = val
        elif key == "version":
            v2_key = v2_key or "version"
            if not _VERSION_RE.match(val):
                out.append(f"{ini_path}:{line_no}: version = {val} is not a valid version")
            else:
                version = val
        elif key == "authors":
            v2_key = v2_key or "authors"
        elif key == "api":
            have_api = True
            try:
                need = int(val, 10)
            except ValueError:
                out.append(f"{ini_path}:{line_no}: api = {val} is not a version number")
            else:
                if need < 1:
                    out.append(f"{ini_path}:{line_no}: api = {val} is not a version number")
                elif need > max_api:
                    out.append(
                        f"{ini_path}:{line_no}: api = {val}, and this port speaks api {max_api}"
                    )
        elif key == "dol_sha1":
            if val.lower() != expected:
                out.append(
                    f"{ini_path}:{line_no}: made for the DOL with SHA-1 {val}, and this is {expected}"
                )
            else:
                have_sha = True
        elif key == "overrides":
            v2_key = v2_key or "overrides"
            ids = val.replace(",", " ").split()
            if not ids:
                out.append(f"{ini_path}:{line_no}: `overrides` must list one or more mod ids")
            elif any(not _ID_RE.match(i) for i in ids):
                out.append(f"{ini_path}:{line_no}: `overrides` contains an invalid id")
            elif len(",".join(ids)) >= 256:
                out.append(f"{ini_path}:{line_no}: `overrides` exceeds 255 characters")
        elif key == "option":
            v2_key = v2_key or "option"
            _validate_option(line_no, ini_path, val, seen_opts, out)
        elif key == "claim":
            v2_key = v2_key or "claim"
            toks = val.split()
            if len(toks) != 2 or toks[0] != "flag":
                out.append(f"{ini_path}:{line_no}: claim = {val}: expected `flag <name>`")
            elif not _CLAIM_NAME_RE.match(toks[1]):
                out.append(f"{ini_path}:{line_no}: claim = flag {toks[1]}: invalid claim name")
            elif claims >= 32:
                out.append(f"{ini_path}:{line_no}: more than 32 claims")
            else:
                claims += 1
        elif key.startswith("x_"):
            continue
        else:
            out.append(f"{ini_path}:{line_no}: `{key}` is not a mod.ini key")

    if not out:
        if manifest == 1 and v2_key:
            why = "manifest = 1" if have_manifest else "no `manifest = 2`"
            out.append(f"{ini_path}: `{v2_key}` is a manifest 2 key, and this mod.ini has {why}")
        if manifest == 2 and not mod_id:
            out.append(f"{ini_path}: manifest 2 and no `id = `")
        if manifest == 2 and not version:
            out.append(f"{ini_path}: manifest 2 and no `version = `")
        if not name:
            out.append(f"{ini_path}: no `name = `")
        if not have_api:
            out.append(f"{ini_path}: no `api = `")
        if not have_sha:
            out.append(f"{ini_path}: no `dol_sha1 = ` naming the DOL it was made for")
    return out
