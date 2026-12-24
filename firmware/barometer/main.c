/* A barometer that copes with difficult hardware. It is the correct BMP280 sample.

   It prints PRESSURE=<hPa> about nine times a second. When it cannot trust the sensor it
   prints ERR=<reason> instead of a pressure, and then tries again:

     ERR=NOSENSOR  no BMP280 answers at the expected address
     ERR=NACK      the sensor refused a transfer
     ERR=BUSY      the bus never became free
     ERR=TIMEOUT   the measurement did not finish in time
     ERR=RESET     the sensor restarted and lost its settings
     ERR=RANGE     the pressure is outside the range of the sensor
     ERR=STALE     the readings have stopped changing

   The serial, timer and I2C code is the same as in firmware/compass/main.c.

   Addresses and bits are listed with their pages in datasheets/stm32f4.md (RM0090
   Rev 23, "RM" below) and datasheets/bmp280.md (BMP280 datasheet rev 1.26, "BMP"). */

#include <stdbool.h>
#include <stdint.h>

#define REG32(address) (*(volatile uint32_t *)(address))

/* Clock switches */
#define RCC_APB1ENR     REG32(0x40023800u + 0x40u)  /* RM p. 65, 246 */
#define TIM2EN          (1u << 0)                   /* RM p. 249 */
#define USART2EN        (1u << 17)                  /* RM p. 248 */
#define I2C1EN          (1u << 21)                  /* RM p. 246 */

/* Serial output */
#define USART2_SR       REG32(0x40004400u + 0x00u)  /* RM p. 67, 1002 */
#define USART2_DR       REG32(0x40004400u + 0x04u)  /* RM p. 1005 */
#define USART2_BRR      REG32(0x40004400u + 0x08u)  /* RM p. 1005 */
#define USART2_CR1      REG32(0x40004400u + 0x0Cu)  /* RM p. 1005 */
#define USART_TXE       (1u << 7)                   /* RM p. 1003 */
#define USART_UE        (1u << 13)                  /* RM p. 1006 */
#define USART_TE        (1u << 3)                   /* RM p. 1007 */

/* Millisecond timer */
#define TIM2_CR1        REG32(0x40000000u + 0x00u)  /* RM p. 67, 624 */
#define TIM2_EGR        REG32(0x40000000u + 0x14u)  /* RM p. 631 */
#define TIM2_CNT        REG32(0x40000000u + 0x24u)  /* RM p. 638 */
#define TIM2_PSC        REG32(0x40000000u + 0x28u)  /* RM p. 638 */
#define TIM_CEN         (1u << 0)                   /* RM p. 625: count */
#define TIM_UG          (1u << 0)                   /* RM p. 632: load the prescaler now */

/* I2C bus */
#define I2C1_CR1        REG32(0x40005400u + 0x00u)  /* RM p. 67, 855 */
#define I2C1_CR2        REG32(0x40005400u + 0x04u)  /* RM p. 857 */
#define I2C1_DR         REG32(0x40005400u + 0x10u)  /* RM p. 860 */
#define I2C1_SR1        REG32(0x40005400u + 0x14u)  /* RM p. 860 */
#define I2C1_SR2        REG32(0x40005400u + 0x18u)  /* RM p. 863 */
#define I2C1_CCR        REG32(0x40005400u + 0x1Cu)  /* RM p. 865 */
#define I2C1_TRISE      REG32(0x40005400u + 0x20u)  /* RM p. 866 */
#define I2C_PE          (1u << 0)                   /* RM p. 857: I2C on */
#define I2C_START       (1u << 8)                   /* RM p. 856 */
#define I2C_STOP        (1u << 9)                   /* RM p. 856 */
#define I2C_ACK         (1u << 10)                  /* RM p. 856: say "more please" */
#define I2C_SB          (1u << 0)                   /* RM p. 863: START was sent */
#define I2C_ADDR        (1u << 1)                   /* RM p. 863: address was accepted */
#define I2C_BTF         (1u << 2)                   /* RM p. 863: byte fully sent */
#define I2C_BUSY        (1u << 1)                   /* RM p. 864, in SR2: bus in use */
#define I2C_AF          (1u << 10)                  /* RM p. 861: nobody answered */
#define I2C_RXNE        (1u << 6)                   /* RM p. 862: a byte has arrived */
#define I2C_TXE         (1u << 7)                   /* RM p. 862: ready for a byte */

/* BMP280 sensor */
#define BMP_WRITE       0xECu                       /* BMP p. 28: address 0x76, write */
#define BMP_READ        0xEDu                       /* BMP p. 28: address 0x76, read */
#define BMP_TRIM        0x88u                       /* BMP p. 21, 24: 12 trim values */
#define BMP_ID          0xD0u                       /* BMP p. 24 */
#define BMP_RESET       0xE0u                       /* BMP p. 24 */
#define BMP_STATUS      0xF3u                       /* BMP p. 24, 25 */
#define BMP_CONTROL     0xF4u                       /* BMP p. 24, 25 */
#define BMP_DATA        0xF7u                       /* BMP p. 24: pressure, then temperature */
#define BMP_ID_VALUE    0x58u                       /* BMP p. 24 */
#define BMP_RESET_WORD  0xB6u                       /* BMP p. 24 */
#define BMP_MEASURING   (1u << 3)                   /* BMP p. 25: a measurement is running */
#define BMP_UPDATING    (1u << 0)                   /* BMP p. 25: trim values are being copied */
#define BMP_MODE        3u                          /* BMP p. 25: 0 is sleep mode */
#define BMP_FORCED      1u                          /* BMP p. 15: measure once, then sleep */
#define BMP_NO_RESULT   0x80000                     /* BMP p. 24: nothing measured yet */

/* Temperature x1 and pressure x4, "standard resolution": BMP p. 12, 25, 26. */
#define SETTING         ((1u << 5) | (3u << 2))

#define LOWEST_PA       30000u                      /* BMP p. 7: 300 hPa */
#define HIGHEST_PA      110000u                     /* BMP p. 7: 1100 hPa */

/* Our own limits, not from a datasheet. */
#define BUS_LIMIT_MS    10u   /* one I2C step takes well under a millisecond */
#define START_UP_MS     3u    /* the sensor needs 2 ms after a restart, BMP p. 8 */
#define READY_LIMIT_MS  50u   /* the slowest measurement takes 13.3 ms, BMP p. 18 */
#define STALE_LIMIT     5u    /* a real reading always has some noise, BMP p. 15 */

/* The result of every step. */
typedef enum { OK, NOSENSOR, NACK, BUSY, TIMEOUT, RESET, RANGE, STALE } problem_t;

static const char *const problem_names[] = {
    "OK", "NOSENSOR", "NACK", "BUSY", "TIMEOUT", "RESET", "RANGE", "STALE",
};

/* Every sensor is a little different. The factory stored these numbers in it: BMP p. 21. */
static struct {
    uint16_t t1;
    int16_t t2, t3;
    uint16_t p1;
    int16_t p2, p3, p4, p5, p6, p7, p8, p9;
} trim;

/* ---- Serial output ---- */

static void usart2_init(void)
{
    RCC_APB1ENR |= USART2EN;
    USART2_CR1 = USART_UE;
    USART2_BRR = (8u << 4) | 11u;  /* 115200 baud at 16 MHz, RM p. 977 */
    USART2_CR1 |= USART_TE;
}

static void print_char(char c)
{
    while ((USART2_SR & USART_TXE) == 0) {
    }
    USART2_DR = (uint8_t)c;
}

static void print_text(const char *text)
{
    while (*text != '\0') {
        print_char(*text++);
    }
}

static void print_number(uint32_t number)
{
    if (number >= 10) {
        print_number(number / 10);
    }
    print_char((char)('0' + number % 10));
}

/* ---- Time ---- */

/* TIM2 counts once per millisecond: 16 MHz / 16000. */
static void timer_init(void)
{
    RCC_APB1ENR |= TIM2EN;
    TIM2_PSC = 16000u - 1u;
    TIM2_EGR = TIM_UG;
    TIM2_CR1 = TIM_CEN;
}

static void delay_ms(uint32_t ms)
{
    uint32_t start = TIM2_CNT;
    while (TIM2_CNT - start < ms) {
        /* A short pause between looks. Looking non-stop is very slow to simulate. */
        for (volatile uint32_t i = 0; i < 300; i++) {
        }
    }
}

/* ---- I2C ---- */

/* 100 kHz from a 16 MHz clock (62.5 ns per tick). */
static void i2c1_init(void)
{
    RCC_APB1ENR |= I2C1EN;
    I2C1_CR2 = 16u;    /* the clock in MHz, RM p. 858 */
    I2C1_CCR = 80u;    /* 5000 ns high and 5000 ns low, RM p. 865 */
    I2C1_TRISE = 17u;  /* 1000 ns / 62.5 ns + 1, RM p. 866 */
    I2C1_CR1 = I2C_PE;
}

/* A few microseconds between two looks at a register. Looking non-stop is very slow
   to simulate and fills the recording with millions of lines. */
static void short_pause(void)
{
    for (volatile uint32_t i = 0; i < 50; i++) {
    }
}

/* Wait for a bit in SR1, but never for ever. */
static problem_t i2c1_wait(uint32_t bit)
{
    uint32_t start = TIM2_CNT;
    while ((I2C1_SR1 & bit) == 0) {
        if ((I2C1_SR1 & I2C_AF) != 0) {
            return NACK;
        }
        if (TIM2_CNT - start > BUS_LIMIT_MS) {
            return BUSY;
        }
        short_pause();
    }
    return OK;
}

/* Send START, then the address byte. Its last bit says read or write. */
static problem_t i2c1_start(uint32_t address_byte)
{
    I2C1_CR1 |= I2C_START | I2C_ACK;
    problem_t problem = i2c1_wait(I2C_SB);
    if (problem != OK) {
        return problem;
    }
    I2C1_DR = address_byte;
    return i2c1_wait(I2C_ADDR);
}

static problem_t i2c1_send(uint32_t byte)
{
    I2C1_DR = byte;
    return i2c1_wait(I2C_BTF);
}

/* START, address+write, then the bytes. The caller sends STOP. */
static problem_t i2c1_send_all(const uint8_t *bytes, uint32_t count)
{
    /* Wait until the bus is free, RM p. 842, 864. */
    uint32_t start = TIM2_CNT;
    while ((I2C1_SR2 & I2C_BUSY) != 0) {
        if (TIM2_CNT - start > BUS_LIMIT_MS) {
            return BUSY;
        }
        short_pause();
    }

    problem_t problem = i2c1_start(BMP_WRITE);
    (void)I2C1_SR2;  /* reading SR1 then SR2 clears ADDR, RM p. 863 */
    for (uint32_t i = 0; i < count && problem == OK; i++) {
        problem = i2c1_send(bytes[i]);
    }
    return problem;
}

/* After a problem: clear the error flags and let go of the bus, RM p. 846, 861. */
static problem_t i2c1_give_up(problem_t problem)
{
    I2C1_SR1 = 0;
    I2C1_CR1 |= I2C_STOP;
    return problem;
}

/* START, address+write, register number, value, STOP: BMP p. 28. */
static problem_t sensor_write(uint8_t reg, uint8_t value)
{
    const uint8_t bytes[2] = {reg, value};
    problem_t problem = i2c1_send_all(bytes, 2);
    if (problem != OK) {
        return i2c1_give_up(problem);
    }
    I2C1_CR1 |= I2C_STOP;
    return OK;
}

/* START, address+write, register number, START again, address+read, bytes, STOP. The sensor
   moves to the next register by itself: BMP p. 29. */
static problem_t sensor_read(uint8_t reg, uint8_t *data, uint32_t count)
{
    problem_t problem = i2c1_send_all(&reg, 1);
    if (problem == OK) {
        problem = i2c1_start(BMP_READ);
    }
    if (problem != OK) {
        return i2c1_give_up(problem);
    }
    if (count == 1) {
        I2C1_CR1 &= ~I2C_ACK;  /* one byte only, RM p. 844 */
    }
    (void)I2C1_SR2;

    for (uint32_t i = 0; i < count; i++) {
        if (i == count - 1) {
            /* Before the last byte: answer it with NACK, then send STOP. */
            I2C1_CR1 = (I2C1_CR1 & ~I2C_ACK) | I2C_STOP;
        }
        problem = i2c1_wait(I2C_RXNE);
        if (problem != OK) {
            return i2c1_give_up(problem);
        }
        data[i] = (uint8_t)I2C1_DR;
    }
    return OK;
}

/* ---- Barometer ---- */

/* Wait until the sensor is not busy. Its settings must still be there afterwards. */
static problem_t wait_until_ready(uint32_t setting)
{
    uint32_t start = TIM2_CNT;
    for (;;) {
        uint8_t now[2];  /* the status register, then the control register */
        problem_t problem = sensor_read(BMP_STATUS, now, 2);
        if (problem != OK) {
            return problem;
        }
        if ((now[1] & ~BMP_MODE) != setting) {
            return RESET;
        }
        /* In forced mode the sensor goes back to sleep by itself when it is done: BMP p. 15. */
        if ((now[0] & (BMP_MEASURING | BMP_UPDATING)) == 0 && (now[1] & BMP_MODE) == 0) {
            return OK;
        }
        if (TIM2_CNT - start > READY_LIMIT_MS) {
            return TIMEOUT;
        }
        delay_ms(1);
    }
}

/* Check that the right part is fitted, restart it, and read its trim values. */
static problem_t sensor_init(void)
{
    uint8_t id;
    uint8_t bytes[24];

    problem_t problem = sensor_read(BMP_ID, &id, 1);
    if (problem == OK && id != BMP_ID_VALUE) {
        return NOSENSOR;
    }
    if (problem == OK) {
        /* The chip may have restarted while the sensor kept old settings. So clear them. */
        problem = sensor_write(BMP_RESET, BMP_RESET_WORD);
    }
    if (problem == OK) {
        delay_ms(START_UP_MS);
        problem = wait_until_ready(0);
    }
    if (problem == OK) {
        problem = sensor_read(BMP_TRIM, bytes, sizeof bytes);
    }
    if (problem != OK) {
        /* A part that has never answered is missing, not just busy for a moment. */
        return problem == NACK ? NOSENSOR : problem;
    }

    uint16_t word[12];
    for (uint32_t i = 0; i < 12; i++) {
        word[i] = (uint16_t)(bytes[2 * i] | (bytes[2 * i + 1] << 8));  /* low byte first */
    }
    trim.t1 = word[0];
    trim.t2 = (int16_t)word[1];
    trim.t3 = (int16_t)word[2];
    trim.p1 = word[3];
    trim.p2 = (int16_t)word[4];
    trim.p3 = (int16_t)word[5];
    trim.p4 = (int16_t)word[6];
    trim.p5 = (int16_t)word[7];
    trim.p6 = (int16_t)word[8];
    trim.p7 = (int16_t)word[9];
    trim.p8 = (int16_t)word[10];
    trim.p9 = (int16_t)word[11];
    return OK;
}

/* A 20-bit number: high byte, low byte, then four more bits: BMP p. 26, 27. */
static int32_t raw_value(const uint8_t *data)
{
    return (int32_t)(((uint32_t)data[0] << 12) | ((uint32_t)data[1] << 4) | (data[2] >> 4));
}

/* The temperature in the unit that the pressure formula needs ("t_fine"): BMP p. 22. */
static int32_t fine_temperature(int32_t raw)
{
    int32_t part = (raw >> 4) - trim.t1;
    int32_t first = (((raw >> 3) - (trim.t1 * 2)) * trim.t2) >> 11;
    int32_t second = (((part * part) >> 12) * trim.t3) >> 14;
    return first + second;
}

/* The pressure in pascals. This is the 64-bit formula of BMP p. 22. It writes a shift to
   the left as a multiplication, because C does not allow that shift for negative numbers. */
static uint32_t pressure_pa(int32_t raw, int32_t fine)
{
    int64_t a = (int64_t)fine - 128000;
    int64_t b = a * a * trim.p6 + a * trim.p5 * (1LL << 17) + trim.p4 * (1LL << 35);
    int64_t c = ((a * a * trim.p3) >> 8) + a * trim.p2 * (1LL << 12);
    c = (((1LL << 47) + c) * trim.p1) >> 33;
    if (c == 0) {
        return 0;  /* never divide by zero */
    }
    int64_t p = (((int64_t)(1048576 - raw) * (1LL << 31) - b) * 3125) / c;
    int64_t d = (trim.p9 * (p >> 13) * (p >> 13)) >> 25;
    int64_t e = (trim.p8 * p) >> 19;
    p = ((p + d + e) >> 8) + trim.p7 * 16;
    return (uint32_t)((p + 128) >> 8);  /* the formula gives 1/256 of a pascal */
}

/* One trustworthy pressure in pascals, or the reason why there is none. */
static problem_t read_pressure(uint32_t *pascals)
{
    static int32_t last_pressure, last_temperature;
    static uint32_t same;
    uint8_t data[6];

    problem_t problem = sensor_write(BMP_CONTROL, SETTING | BMP_FORCED);
    if (problem == OK) {
        problem = wait_until_ready(SETTING);
    }
    if (problem == OK) {
        problem = sensor_read(BMP_DATA, data, 6);  /* all six at once: BMP p. 20 */
    }
    if (problem != OK) {
        return problem;
    }

    int32_t pressure = raw_value(&data[0]);
    int32_t temperature = raw_value(&data[3]);
    if (pressure == BMP_NO_RESULT && temperature == BMP_NO_RESULT) {
        return RESET;  /* it restarted just before the data was read */
    }
    bool changed = pressure != last_pressure || temperature != last_temperature;
    last_pressure = pressure;
    last_temperature = temperature;
    same = changed ? 0 : same + 1;

    uint32_t result = pressure_pa(pressure, fine_temperature(temperature));
    if (result < LOWEST_PA || result > HIGHEST_PA) {
        return RANGE;
    }
    if (same >= STALE_LIMIT) {
        return STALE;
    }
    *pascals = result;
    return OK;
}

int main(void)
{
    bool is_set_up = false;

    usart2_init();
    timer_init();
    i2c1_init();
    print_text("READY\n");

    for (;;) {
        uint32_t pascals = 0;
        problem_t problem = is_set_up ? OK : sensor_init();
        if (problem == OK) {
            is_set_up = true;
            problem = read_pressure(&pascals);
        }

        if (problem == OK) {
            print_text("PRESSURE=");  /* 100 pascals are 1 hPa */
            print_number(pascals / 100);
            print_char('.');
            print_number(pascals / 10 % 10);
            print_number(pascals % 10);
        } else {
            print_text("ERR=");
            print_text(problem_names[problem]);
            if (problem == RESET) {
                is_set_up = false;  /* set it up again */
            }
        }
        print_char('\n');
        delay_ms(100);
    }
}
