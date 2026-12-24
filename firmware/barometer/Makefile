# Builds build/barometer.elf. Use "make" to build and "make clean" to delete it.

CC := arm-none-eabi-gcc

CPU := -mcpu=cortex-m4 -mthumb -mfloat-abi=soft

# -ffreestanding: there is no operating system or C library.
# -fno-tree-loop-distribute-patterns: stop the compiler turning the startup loops
#   into calls to memcpy and memset, which do not exist here.
CFLAGS := $(CPU) -std=c11 -Og -g -Wall -Wextra -ffreestanding \
          -fno-tree-loop-distribute-patterns
LDFLAGS := $(CPU) -nostdlib -T linker.ld -Wl,-Map=build/barometer.map

# The compiler's own library, for dividing 64-bit numbers.
LDLIBS := -lgcc

OBJECTS := build/startup.o build/main.o

.PHONY: all clean

all: build/barometer.elf

build/barometer.elf: $(OBJECTS) linker.ld
	$(CC) $(LDFLAGS) $(OBJECTS) $(LDLIBS) -o $@

build/%.o: %.c Makefile | build
	$(CC) $(CFLAGS) -c $< -o $@

build:
	mkdir -p $@

clean:
	rm -rf build
