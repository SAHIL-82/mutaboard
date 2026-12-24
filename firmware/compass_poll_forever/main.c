/* A compass with one bug on purpose: it waits for "data ready" with no time limit.

   On a part whose status register does not work, "data ready" never comes and
   this program hangs without printing any heading.

   Addresses and bits are listed with their pages in datasheets/stm32f4.md (RM0090
   Rev 23, "RM" below) and datasheets/hmc5883l.md (HMC5883L datasheet, "HMC"). */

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
#define I2C_RXNE        (1u << 6)                   /* RM p. 862: a byte has arrived */
#define I2C_TXE         (1u << 7)                   /* RM p. 862: ready for a byte */

/* HMC5883L sensor */
#define HMC_WRITE       0x3Cu                       /* HMC p. 2, 17: address 0x1E, write */
#define HMC_READ        0x3Du                       /* HMC p. 2, 17: address 0x1E, read */
#define HMC_CONFIG_A    0x00u                       /* HMC p. 11 */
#define HMC_CONFIG_B    0x01u                       /* HMC p. 11 */
#define HMC_MODE        0x02u                       /* HMC p. 11 */
#define HMC_DATA_X      0x03u                       /* HMC p. 11 */
#define HMC_STATUS      0x09u                       /* HMC p. 11 */
#define HMC_RDY         (1u << 0)                   /* HMC p. 16: new data is ready */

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

/* Wait until the last STOP is finished and the bus is free, RM p. 857, 864. */
static void i2c1_wait_until_free(void)
{
    while ((I2C1_SR2 & I2C_BUSY) != 0) {
    }
}

/* Send START, then the address byte. Its last bit says read or write. */
static void i2c1_start(uint32_t address_byte)
{
    I2C1_CR1 = I2C_PE | I2C_START | I2C_ACK;
    while ((I2C1_SR1 & I2C_SB) == 0) {
    }
    I2C1_DR = address_byte;
    while ((I2C1_SR1 & I2C_ADDR) == 0) {
    }
}

static void i2c1_send(uint32_t byte)
{
    while ((I2C1_SR1 & I2C_TXE) == 0) {
    }
    I2C1_DR = byte;
    while ((I2C1_SR1 & I2C_BTF) == 0) {
    }
}

/* START, address+write, register number, value, STOP. */
static void sensor_write(uint32_t reg, uint32_t value)
{
    i2c1_wait_until_free();
    i2c1_start(HMC_WRITE);
    (void)I2C1_SR2;  /* reading SR1 then SR2 clears ADDR, RM p. 863 */
    i2c1_send(reg);
    i2c1_send(value);
    I2C1_CR1 = I2C_PE | I2C_STOP;
}

/* START, address+write, register number, START again, address+read, bytes, STOP. */
static void sensor_read(uint32_t reg, uint8_t *data, uint32_t count)
{
    i2c1_wait_until_free();
    i2c1_start(HMC_WRITE);
    (void)I2C1_SR2;
    i2c1_send(reg);

    i2c1_start(HMC_READ);
    if (count == 1) {
        I2C1_CR1 = I2C_PE;  /* ACK off: one byte only, RM p. 844 */
    }
    (void)I2C1_SR2;

    for (uint32_t i = 0; i < count; i++) {
        if (i == count - 1) {
            /* Before the last byte: answer it with NACK, then send STOP. */
            I2C1_CR1 = I2C_PE | I2C_STOP;
        }
        while ((I2C1_SR1 & I2C_RXNE) == 0) {
        }
        data[i] = (uint8_t)I2C1_DR;
    }
}

/* ---- Compass ---- */

static void sensor_init(void)
{
    sensor_write(HMC_CONFIG_A, 0x70u);  /* 8 samples, 15 Hz, normal: HMC p. 12 */
    sensor_write(HMC_CONFIG_B, 0x20u);  /* 1090 counts per gauss: HMC p. 13 */
    sensor_write(HMC_MODE, 0x00u);      /* measure continuously: HMC p. 14 */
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

static void print_heading(int32_t x, int32_t y)
{
    uint32_t tenths = heading_tenths(x, y);
    print_text("HEADING=");
    print_number(tenths / 10);
    print_char('.');
    print_number(tenths % 10);
    print_char('\n');
}

int main(void)
{
    uint8_t status;
    uint8_t data[6];

    usart2_init();
    timer_init();
    i2c1_init();
    sensor_init();
    print_text("READY\n");

    for (;;) {
        /* THE BUG: if "data ready" never comes, this loop never ends. */
        do {
            delay_ms(1);
            sensor_read(HMC_STATUS, &status, 1);
        } while ((status & HMC_RDY) == 0);

        /* All six bytes, in the sensor's order X, Z, Y: HMC p. 11. */
        sensor_read(HMC_DATA_X, data, 6);
        print_heading(axis(&data[0]), axis(&data[4]));
        delay_ms(100);
    }
}
