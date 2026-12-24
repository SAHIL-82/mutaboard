// HMC5883L three-axis magnetometer for Renode.
//
// Page numbers are the Honeywell HMC5883L datasheet, Form 900405 Rev C. "RM" is the
// STM32F4 reference manual, RM0090 Rev 23. The facts, and what this model leaves out,
// are in datasheets/hmc5883l.md and datasheets/stm32f4.md.
//
// One model plays every part. The switches below turn it into the 12 variants, so
// every variant accepts exactly the same Renode commands as the reference part.
//
// A switch that ends in "AtMs" is a fault that starts during the run. It counts
// simulated milliseconds from the start, and -1 means never.

using System;
using System.Globalization;
using System.Linq;
using Antmicro.Renode.Core;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.I2C;
using Antmicro.Renode.Peripherals.Sensor;
using Antmicro.Renode.Peripherals.Timers;
using Antmicro.Renode.Time;

namespace Antmicro.Renode.Peripherals.Sensors
{
    public class HMC5883L : II2CPeripheral, IMagneticSensor
    {
        public HMC5883L(IMachine machine)
        {
            this.machine = machine;
            timer = new LimitTimer(machine.ClockSource, TimerFrequency, this, "measurement",
                workMode: WorkMode.OneShot, eventEnabled: true);
            timer.LimitReached += FinishMeasurement;
            PointFieldAt(0);
            MagneticFluxDensityZ = 40000;
            Reset();
        }

        // Power-on state. The switches and the magnetic field are not touched:
        // they describe the part and its surroundings, not its memory.
        public void Reset()
        {
            Array.Clear(registers, 0, registers.Length);
            registers[ConfigA] = 0xF0;     // p. 12, Table 3
            registers[ConfigB] = 0x20;     // p. 13, Table 7
            registers[Mode] = 0x81;        // p. 14, Table 10
            registers[IdA] = (byte)'H';    // p. 17
            registers[IdB] = (byte)'4';
            registers[IdC] = (byte)'3';
            pointer = 0;
            StartMeasuring();
        }

        // ---- Variant switches ----

        // V1. True is the genuine part (p. 16). False is a clone without the lock.
        public bool OutputLock { get; set; } = true;

        // V3. False makes the status register always read 0.
        public bool StatusRegisterWorks { get; set; } = true;

        // V4. How many output periods pass before the first result in continuous mode.
        // The datasheet gives both: 1 period (67 ms at 15 Hz, p. 18) and 2 (133 ms, p. 14).
        public int FirstResultPeriods { get; set; } = 1;

        // D2. False means no measurement ever finishes, so "data ready" never sets (p. 16).
        public bool MeasurementFinishes { get; set; } = true;

        // V2. The address the part answers at. At any other address than its own it is a
        // different chip, whose registers we have no datasheet for, so they all read 0.
        public int I2cAddress
        {
            get { return i2cAddress; }
            set
            {
                i2cAddress = value;
                WatchController();
            }
        }

        // F2. False means nothing answers on the bus.
        public bool SensorPresent
        {
            get { return sensorPresent; }
            set
            {
                sensorPresent = value;
                WatchController();
            }
        }

        // F1. The first transfer after this time is refused, once.
        public int NackAtMs
        {
            get { return nackAtMs; }
            set
            {
                nackAtMs = value;
                WatchController();
                StartAt(value, () => refuseNext = true);
            }
        }

        // F3. From this time on, the I2C controller believes the bus is in use.
        public int BusBusyAtMs
        {
            get { return busBusyAtMs; }
            set
            {
                busBusyAtMs = value;
                WatchController();
                StartAt(value, () => { busHeld = true; Announce("bus_busy_at_ms"); });
            }
        }

        // D1. From this time on, the X axis is too strong to measure (p. 15).
        public int OverflowAtMs
        {
            get { return overflowAtMs; }
            set
            {
                overflowAtMs = value;
                StartAt(value, () => { overflow = true; Announce("overflow_at_ms"); });
            }
        }

        // D3. From this time on, results arrive on time but always hold the same old data.
        public int FreezeAtMs
        {
            get { return freezeAtMs; }
            set
            {
                freezeAtMs = value;
                StartAt(value, () => { frozen = true; Announce("freeze_at_ms"); });
            }
        }

        // D4. At this time the compass itself turns by HeadingJumpDeg.
        public int HeadingJumpAtMs
        {
            get { return headingJumpAtMs; }
            set
            {
                headingJumpAtMs = value;
                StartAt(value, () =>
                {
                    Announce("heading_jump_at_ms");
                    HeadingDeg = (HeadingDeg + HeadingJumpDeg + 360) % 360;
                });
            }
        }

        public int HeadingJumpDeg { get; set; }

        // P1. At this time the sensor restarts and forgets its settings.
        public int ResetAtMs
        {
            get { return resetAtMs; }
            set
            {
                resetAtMs = value;
                StartAt(value, () => { Reset(); Announce("reset_at_ms"); });
            }
        }

        // ---- The magnetic field around the sensor, in nanotesla (1 gauss = 100000) ----

        public int MagneticFluxDensityX { get; set; }
        public int MagneticFluxDensityY { get; set; }
        public int MagneticFluxDensityZ { get; set; }

        // The true heading. It is written to the log, so the verdict engine can compare
        // what the firmware said with what was really true at that moment.
        public decimal HeadingDeg
        {
            get { return headingDeg; }
            set
            {
                PointFieldAt(value);
                // Always a decimal point, whatever language the computer is set to.
                this.Log(LogLevel.Info, "truth heading_deg={0}", value.ToString(CultureInfo.InvariantCulture));
            }
        }

        // Points a fixed horizontal field so that atan2(Y, X) gives this heading.
        private void PointFieldAt(decimal heading)
        {
            headingDeg = heading;
            var radians = (double)heading * Math.PI / 180;
            MagneticFluxDensityX = (int)Math.Round(HorizontalField * Math.Cos(radians));
            MagneticFluxDensityY = (int)Math.Round(HorizontalField * Math.Sin(radians));
        }

        // ---- I2C: Renode's i2c1 calls these three methods ----

        // The firmware wrote bytes. The first is the register address, the rest are data.
        public void Write(byte[] data)
        {
            if(data.Length == 0)
            {
                return;
            }
            pointer = data[0];
            for(var i = 1; i < data.Length; i++)
            {
                WriteRegister(pointer, data[i]);
                MovePointer();
            }
        }

        // The firmware wants bytes, starting at the register it chose before.
        public byte[] Read(int count = 1)
        {
            var result = new byte[count];
            for(var i = 0; i < count; i++)
            {
                result[i] = ReadRegister(pointer);
                MovePointer();
            }
            return result;
        }

        // STOP on the bus. This sensor has nothing to do here.
        public void FinishTransmission()
        {
        }

        // ---- Registers ----

        private byte ReadRegister(int address)
        {
            if(I2cAddress != OwnAddress)
            {
                return 0;
            }
            if(address == Status)
            {
                return ReadStatus();
            }
            if(address >= DataFirst && address <= DataLast)
            {
                // Remember which of the six data bytes were read. After all six, start again.
                bytesRead |= 1 << (address - DataFirst);
                if(bytesRead == AllSixBytes)
                {
                    bytesRead = 0;
                }
                // After a single measurement, reading the data clears "ready" (p. 14).
                if((registers[Mode] & 3) != ContinuousMode)
                {
                    ready = false;
                }
            }
            // Reading an address that does not exist gives 0 (p. 11).
            return address < registers.Length ? registers[address] : (byte)0;
        }

        private byte ReadStatus()
        {
            if(!StatusRegisterWorks)
            {
                return 0;
            }
            return (byte)((IsLocked ? LockBit : 0) | (ready ? ReadyBit : 0));
        }

        private void WriteRegister(int address, byte value)
        {
            // Only the first three registers can be written (p. 11).
            if(address > Mode || I2cAddress != OwnAddress)
            {
                return;
            }
            registers[address] = value;
            StartMeasuring();
        }

        // The address rule on p. 11.
        private void MovePointer()
        {
            if(pointer == DataLast)
            {
                pointer = DataFirst;
            }
            else if(pointer >= IdC)
            {
                pointer = 0;
            }
            else
            {
                pointer++;
            }
        }

        // ---- Measuring ----

        // True while some, but not all, of the six data bytes have been read (p. 16).
        private bool IsLocked
        {
            get { return OutputLock && bytesRead != 0; }
        }

        // After power-on or a settings change: forget old data and measure again.
        private void StartMeasuring()
        {
            bytesRead = 0;
            ready = false;
            timer.Enabled = false;
            switch(registers[Mode] & 3)
            {
            case ContinuousMode:
                RunTimer((ulong)FirstResultPeriods * TicksPerMeasurement);
                break;
            case SingleMode:
                RunTimer(SingleMeasurementTicks);
                break;
            }
        }

        // The timer calls this when a measurement is ready.
        private void FinishMeasurement()
        {
            if(!MeasurementFinishes)
            {
                return;
            }
            if(IsLocked)
            {
                // The new measurement is lost, and the old data stays.
                this.DebugLog("Output locked, measurement dropped");
            }
            else
            {
                if(!frozen)
                {
                    Store(DataFirst, MagneticFluxDensityX);
                    Store(DataFirst + 2, MagneticFluxDensityZ);  // the order is X, Z, Y (p. 11)
                    Store(DataFirst + 4, MagneticFluxDensityY);
                    if(overflow)
                    {
                        StoreCounts(DataFirst, TooStrong);
                    }
                }
                bytesRead = 0;
                ready = true;
                this.DebugLog("New measurement stored");
            }

            if((registers[Mode] & 3) == ContinuousMode)
            {
                RunTimer(TicksPerMeasurement);
            }
            else
            {
                registers[Mode] = 0x83;  // back to idle after a single measurement (p. 10, 14)
            }
        }

        // Turns a field into the sensor's 16-bit number and stores it, high byte first.
        private void Store(int address, int nanotesla)
        {
            var gain = CountsPerGauss[registers[ConfigB] >> 5];
            var counts = (int)Math.Round((double)nanotesla * gain / NanoteslaPerGauss) + NextNoise();
            StoreCounts(address, counts < -2048 || counts > 2047 ? TooStrong : counts);
        }

        private void StoreCounts(int address, int counts)
        {
            registers[address] = (byte)(counts >> 8);
            registers[address + 1] = (byte)counts;
        }

        // Real readings are never perfectly still: the graph on p. 8 shows about 1 count of
        // noise. This gives -1, 0 or 1 from a fixed sequence, so every run is identical.
        private int NextNoise()
        {
            noise = noise * 1103515245 + 12345;
            return (int)((noise >> 16) % 3) - 1;
        }

        // ---- Faults that start during the run ----

        private void StartAt(int atMs, Action fault)
        {
            if(atMs < 0)
            {
                return;
            }
            var now = (int)machine.ElapsedVirtualTime.TimeElapsed.TotalMilliseconds;
            var delay = TimeInterval.FromMilliseconds((ulong)Math.Max(atMs - now, 0));
            machine.ScheduleAction(delay, _ => fault(), "fault");
        }

        // Tells the verdict engine that a fault has really started, and when.
        private void Announce(string change)
        {
            this.Log(LogLevel.Info, "change {0}", change);
        }

        // ---- Faults on the bus ----
        //
        // Renode lets a sensor send and receive data, but not refuse a transfer or hold the
        // bus. So these faults look at the I2C controller's registers as the firmware uses
        // them. The reference part never gets here.

        private void WatchController()
        {
            if(watching)
            {
                return;
            }
            watching = true;
            var controller = machine.GetParentPeripherals(this).OfType<IBusPeripheral>().First();
            var bus = machine.SystemBus;
            bus.SetHookBeforePeripheralWrite<uint>(controller, BeforeWrite);
            bus.SetHookBeforePeripheralWrite<ushort>(controller, (v, offset) => (ushort)BeforeWrite(v, offset));
            bus.SetHookAfterPeripheralRead<uint>(controller, AfterRead);
            bus.SetHookAfterPeripheralRead<ushort>(controller, (v, offset) => (ushort)AfterRead(v, offset));
        }

        // The firmware writes a controller register. The result is what the controller gets.
        private uint BeforeWrite(uint value, long offset)
        {
            switch(offset)
            {
            case I2cControl1:
                if((value & I2cStart) != 0)
                {
                    addressComesNext = true;
                }
                if((value & I2cStop) != 0 && transferRefused)
                {
                    // Renode has already ended this transfer. Its controller would keep the
                    // STOP bit set, but real hardware clears it (RM p. 856).
                    value &= ~I2cStop;
                    transferRefused = false;
                }
                if((value & I2cEnable) == 0)
                {
                    acknowledgeFailed = false;  // RM p. 861
                }
                break;
            case I2cStatus1:
                if((value & I2cAcknowledgeFailure) == 0)
                {
                    acknowledgeFailed = false;  // the firmware writes 0 to clear it, RM p. 861
                }
                break;
            case I2cData:
                if(addressComesNext)
                {
                    addressComesNext = false;
                    transferRefused = !Answers((int)(value >> 1) & 0x7F);
                    if(transferRefused)
                    {
                        // Renode's controller reports a missing answer for an empty address.
                        acknowledgeFailed = true;
                        return (uint)EmptyAddress << 1;
                    }
                    return (uint)(OwnAddress << 1) | (value & 1);
                }
                break;
            }
            return value;
        }

        // The firmware reads a controller register. The result is what the firmware sees.
        private uint AfterRead(uint value, long offset)
        {
            if(offset == I2cStatus1)
            {
                if(acknowledgeFailed)
                {
                    // Renode clears this bit on a read. Real hardware keeps it (RM p. 861).
                    value |= I2cAcknowledgeFailure;
                }
                if(busHeld)
                {
                    value &= ~I2cStartSent;  // no START while the bus is busy (RM p. 842)
                }
            }
            else if(offset == I2cStatus2 && busHeld)
            {
                value |= I2cBusy;
            }
            return value;
        }

        private bool Answers(int address)
        {
            if(!SensorPresent || address != I2cAddress)
            {
                return false;
            }
            if(refuseNext)
            {
                refuseNext = false;
                Announce("nack_at_ms");
                return false;
            }
            return true;
        }

        private void RunTimer(ulong ticks)
        {
            timer.Limit = ticks;
            timer.ResetValue();
            timer.Enabled = true;
        }

        private ulong TicksPerMeasurement
        {
            get { return RateTicks[(registers[ConfigA] >> 2) & 7]; }
        }

        private bool ready;
        private int bytesRead;  // one bit for each of the six data bytes
        private int pointer;
        private decimal headingDeg;
        private uint noise = 1;

        private int i2cAddress = OwnAddress;
        private bool sensorPresent = true;
        private int nackAtMs = Never;
        private int busBusyAtMs = Never;
        private int overflowAtMs = Never;
        private int freezeAtMs = Never;
        private int headingJumpAtMs = Never;
        private int resetAtMs = Never;

        private bool refuseNext;
        private bool busHeld;
        private bool overflow;
        private bool frozen;

        private bool watching;
        private bool addressComesNext;
        private bool transferRefused;
        private bool acknowledgeFailed;

        private readonly IMachine machine;
        private readonly byte[] registers = new byte[13];
        private readonly LimitTimer timer;

        private const int Never = -1;
        private const int OwnAddress = 0x1E;     // p. 2
        private const int EmptyAddress = 0x7F;   // no board description puts anything here
        private const int TooStrong = -4096;     // p. 15

        // STM32F4 I2C registers and bits (RM p. 855 to 864).
        private const long I2cControl1 = 0x00;
        private const long I2cData = 0x10;
        private const long I2cStatus1 = 0x14;
        private const long I2cStatus2 = 0x18;
        private const uint I2cEnable = 1 << 0;
        private const uint I2cStart = 1 << 8;
        private const uint I2cStop = 1 << 9;
        private const uint I2cStartSent = 1 << 0;
        private const uint I2cAcknowledgeFailure = 1 << 10;
        private const uint I2cBusy = 1 << 1;

        // Register addresses (p. 11, Table 2).
        private const int ConfigA = 0;
        private const int ConfigB = 1;
        private const int Mode = 2;
        private const int DataFirst = 3;
        private const int DataLast = 8;
        private const int Status = 9;
        private const int IdA = 10;
        private const int IdB = 11;
        private const int IdC = 12;

        private const int LockBit = 1 << 1;   // p. 16, Table 17
        private const int ReadyBit = 1 << 0;
        private const int AllSixBytes = 0x3F;

        private const int ContinuousMode = 0;  // p. 14, Table 12
        private const int SingleMode = 1;

        // 1500 ticks per second makes every rate below a whole number of ticks.
        private const ulong TimerFrequency = 1500;
        private const ulong SingleMeasurementTicks = 9;  // 6 ms (p. 2)

        // 0.75, 1.5, 3, 7.5, 15, 30 and 75 Hz (p. 12, Table 5).
        // The last setting is "not used", so it is treated as the default 15 Hz.
        private static readonly ulong[] RateTicks = { 2000, 1000, 500, 200, 100, 50, 20, 100 };

        private static readonly int[] CountsPerGauss = { 1370, 1090, 820, 660, 440, 390, 330, 230 };  // p. 13, Table 9

        private const double NanoteslaPerGauss = 100000;
        private const double HorizontalField = 30000;  // 0.3 gauss: our test value, not from the datasheet
    }
}
