# Builds build/compass_poll_forever.elf. Use "make" to build and "make clean" to delete it.

CC := arm-none-eabi-gcc

CPU := -mcpu=cortex-m4 -mthumb -mfloat-abi=soft

# -ffreestanding: there is no operating system or C library.
# -fno-tree-loop-distribute-patterns: stop the compiler turning the startup loops
#   into calls to memcpy and memset, which do not exist here.
CFLAGS := $(CPU) -std=c11 -Og -g -Wall -Wextra -ffreestanding \
          -fno-tree-loop-distribute-patterns
LDFLAGS := $(CPU) -nostdlib -T linker.ld -Wl,-Map=build/compass_poll_forever.map

OBJECTS := build/startup.o build/main.o

.PHONY: all clean

all: build/compass_poll_forever.elf

build/compass_poll_forever.elf: $(OBJECTS) linker.ld
	$(CC) $(LDFLAGS) $(OBJECTS) -o $@

build/%.o: %.c Makefile | build
	$(CC) $(CFLAGS) -c $< -o $@

build:
	mkdir -p $@

clean:
	rm -rf build
