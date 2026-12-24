# Builds the same program six times: once correct, and once for each mistake in main.c.
# Use "make" to build and "make clean" to delete the results.

CC := arm-none-eabi-gcc

CPU := -mcpu=cortex-m4 -mthumb -mfloat-abi=soft

# See firmware/compass/Makefile for what these options do.
CFLAGS := $(CPU) -std=c11 -Og -g -Wall -Wextra -ffreestanding \
          -fno-tree-loop-distribute-patterns
LDFLAGS := $(CPU) -nostdlib -T linker.ld

PROGRAMS := clean r1 r2_or r2_and r3 r4

.PHONY: all clean

all: $(PROGRAMS:%=build/%.elf)

# r2_or is compiled with -DMISTAKE_R2_OR. "clean" gives a name that main.c never uses.
build/%.elf: main.c startup.c linker.ld Makefile | build
	$(CC) $(CFLAGS) $(LDFLAGS) -DMISTAKE_$(shell echo $* | tr a-z A-Z) startup.c main.c -o $@

build:
	mkdir -p $@

clean:
	rm -rf build
