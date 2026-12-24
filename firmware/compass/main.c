/* A compass that copes with difficult hardware. It is the correct sample.

   It prints HEADING=<degrees> about ten times a second. When it cannot trust the
   sensor it prints ERR=<reason> instead of a heading, and then tries again:

     ERR=NOSENSOR  no HMC5883L answers at the expected address
     ERR=NACK      the sensor refused a transfer
     ERR=BUSY      the bus never became free
     ERR=TIMEOUT   "data ready" did not come in time
     ERR=RESET     the sensor lost its settings
     ERR=RANGE     the magnetic field is too strong to measure
     ERR=STALE     the readings have stopped changing

   Addresses and bits are listed with their pages in datasheets/stm32f4.md (RM0090
   Rev 23, "RM" below) and datasheets/hmc5883l.md (HMC5883L datasheet, "HMC"). */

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

/* HMC5883L sensor */
#define HMC_WRITE       0x3Cu                       /* HMC p. 2, 17: address 0x1E, write */
#define HMC_READ        0x3Du                       /* HMC p. 2, 17: address 0x1E, read */
#define HMC_CONFIG_A    0x00u                       /* HMC p. 11 */
#define HMC_CONFIG_B    0x01u                       /* HMC p. 11 */
#define HMC_MODE        0x02u                       /* HMC p. 11 */
#define HMC_STATUS      0x09u                       /* HMC p. 11 */
#define HMC_ID          0x0Au                       /* HMC p. 11 */
#define HMC_RDY         (1u << 0)                   /* HMC p. 16: new data is ready */
#define HMC_TOO_STRONG  (-4096)                     /* HMC p. 15 */

#define SETTING_A       0x70u                       /* HMC p. 12: 8 samples, 15 Hz, normal */
#define SETTING_B       0x20u                       /* HMC p. 13: 1090 counts per gauss */
#define SETTING_MODE    0x00u                       /* HMC p. 14: measure continuously */

/* Our own limits, not from a datasheet. */
#define BUS_LIMIT_MS    10u   /* one I2C step takes well under a millisecond */
#define READY_LIMIT_MS  300u  /* the slowest first result takes 133 ms, HMC p. 14 */
#define STALE_LIMIT     5u    /* a real reading always moves by a count or so, HMC p. 8 */

/* The result of every step. */
typedef enum { OK, NOSENSOR, NACK, BUSY, TIMEOUT, RESET, RANGE, STALE } problem_t;

static const char *const problem_names[] = {
    "OK", "NOSENSOR", "NACK", "BUSY", "TIMEOUT", "RESET", "RANGE", "STALE",
};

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

    problem_t problem = i2c1_start(HMC_WRITE);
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

/* START, address+write, register number, value, STOP. */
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

/* START, address+write, register number, START again, address+read, bytes, STOP. */
static problem_t sensor_read(uint8_t reg, uint8_t *data, uint32_t count)
{
    problem_t problem = i2c1_send_all(&reg, 1);
    if (problem == OK) {
        problem = i2c1_start(HMC_READ);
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

/* ---- Compass ---- */

/* Check that the right part is fitted, then set it up. */
static problem_t sensor_init(void)
{
    uint8_t id[3];
    problem_t problem = sensor_read(HMC_ID, id, 3);
    if (problem == OK && (id[0] != 'H' || id[1] != '4' || id[2] != '3')) {
        return NOSENSOR;  /* HMC p. 17 */
    }
    if (problem == OK) {
        problem = sensor_write(HMC_CONFIG_A, SETTING_A);
    }
    if (problem == OK) {
        problem = sensor_write(HMC_CONFIG_B, SETTING_B);
    }
    if (problem == OK) {
        problem = sensor_write(HMC_MODE, SETTING_MODE);
    }
    /* A part that has never answered is missing, not just busy for a moment. */
    return problem == NACK ? NOSENSOR : problem;
}

static problem_t wait_until_ready(void)
{
    uint32_t start = TIM2_CNT;
    for (;;) {
        uint8_t status;
        problem_t problem = sensor_read(HMC_STATUS, &status, 1);
        if (problem != OK) {
            return problem;
        }
        if ((status & HMC_RDY) != 0) {
            return OK;
        }
        if (TIM2_CNT - start > READY_LIMIT_MS) {
            return TIMEOUT;
        }
        delay_ms(1);
    }
}

/* The sensor sends the high byte first: HMC p. 15. */
static int32_t axis(const uint8_t *data)
{
    return (int16_t)((data[0] << 8) | data[1]);
}

/* The angle of (x, y) in tenths of a degree, 0 to 3599.
   There is no maths library here, so this uses a formula for angles from 0 to 45
   degrees that is right to within 0.4 degrees, then moves the result to the
   correct eighth of the circle. */
static uint32_t heading_tenths(int32_t x, int32_t y)
{
    int32_t ax = x < 0 ? -x : x;
    int32_t ay = y < 0 ? -y : y;
    int32_t small = ax < ay ? ax : ay;
    int32_t large = ax < ay ? ay : ax;
    if (large == 0) {
        return 0;
    }

    int32_t ratio = small * 1000 / large;
    int32_t angle = (450 * ratio + 156 * ratio * (1000 - ratio) / 1000 + 500) / 1000;
    if (ay > ax) {
        angle = 900 - angle;
    }
    if (x < 0) {
        angle = 1800 - angle;
    }
    if (y < 0) {
        angle = 3600 - angle;
    }
    return (uint32_t)(angle % 3600);
}

/* One trustworthy heading in tenths of a degree, or the reason why there is none. */
static problem_t read_heading(uint32_t *tenths)
{
    static uint8_t last[6];
    static uint32_t same;
    uint8_t all[9];  /* registers 0 to 8: three settings, then X, Z and Y: HMC p. 11 */

    problem_t problem = wait_until_ready();
    if (problem == OK) {
        problem = sensor_read(HMC_CONFIG_A, all, 9);
    }
    if (problem != OK) {
        return problem;
    }
    if (all[0] != SETTING_A || all[1] != SETTING_B || all[2] != SETTING_MODE) {
        return RESET;
    }

    const uint8_t *data = &all[3];
    bool changed = false;
    for (uint32_t i = 0; i < 6; i++) {
        changed = changed || data[i] != last[i];
        last[i] = data[i];
    }
    same = changed ? 0 : same + 1;

    int32_t x = axis(&data[0]);
    int32_t z = axis(&data[2]);
    int32_t y = axis(&data[4]);
    if (x == HMC_TOO_STRONG || y == HMC_TOO_STRONG || z == HMC_TOO_STRONG) {
        return RANGE;
    }
    if (same >= STALE_LIMIT) {
        return STALE;
    }
    *tenths = heading_tenths(x, y);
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
        uint32_t tenths = 0;
        problem_t problem = is_set_up ? OK : sensor_init();
        if (problem == OK) {
            is_set_up = true;
            problem = read_heading(&tenths);
        }

        if (problem == OK) {
            print_text("HEADING=");
            print_number(tenths / 10);
            print_char('.');
            print_number(tenths % 10);
        } else {
            print_text("ERR=");
            print_text(problem_names[problem]);
            if (problem == RESET) {
                is_set_up = false;  /* it needs its settings again */
            }
        }
        print_char('\n');
        delay_ms(100);
    }
}
