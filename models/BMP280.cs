// BMP280 pressure and temperature sensor for Renode, on I2C.
//
// Page numbers are the Bosch BMP280 datasheet, BST-BMP280-DS001-26, revision 1.26. "RM" is
// the STM32F4 reference manual, RM0090 Rev 23. The facts, and what this model leaves out,
// are in datasheets/bmp280.md and datasheets/stm32f4.md.
//
// One model plays every part. The switches below turn it into the variants, so every
// variant accepts exactly the same Renode commands as the reference part.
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
using Antmicro.Renode.Peripherals.Timers;
using Antmicro.Renode.Time;

namespace Antmicro.Renode.Peripherals.Sensors
{
    public class BMP280 : II2CPeripheral
    {
        public BMP280(IMachine machine)
        {
            this.machine = machine;
            timer = new LimitTimer(machine.ClockSource, MicrosecondsPerSecond, this, "phase",
                workMode: WorkMode.OneShot, eventEnabled: true);
            timer.LimitReached += FinishPhase;
            Reset();
        }

        // Power-on state (p. 24, Table 18). The switches and the weather are not touched:
        // they describe the part and its surroundings, not its memory.
        public void Reset()
        {
            Array.Clear(registers, 0, registers.Length);
            registers[ChipId] = 0x58;
            for(var i = 0; i < Trim.Length; i++)
            {
                registers[TrimFirst + 2 * i] = (byte)Trim[i];  // low byte first (p. 21)
                registers[TrimFirst + 2 * i + 1] = (byte)(Trim[i] >> 8);
            }
            StoreRaw(PressureFirst, NoResult);
            StoreRaw(TemperatureFirst, NoResult);
            modeWaits = false;
            pointer = 0;
            ShowNewestResults();
            Enter(Phase.Starting, StartUpTime);
        }

        // ---- Variant switches ----

        // V4. True uses the maximum measurement time on p. 18, false the typical one.
        public bool MaximumMeasurementTime { get; set; }

        // D2. False means no measurement ever finishes, so "measuring" stays 1 (p. 25).
        public bool MeasurementFinishes { get; set; } = true;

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

        // D1. From this time on, the pressure is above the sensor's range (p. 7).
        public int OutOfRangeAtMs
        {
            get { return outOfRangeAtMs; }
            set
            {
                outOfRangeAtMs = value;
                StartAt(value, () => { outOfRange = true; Announce("out_of_range_at_ms"); });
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

        // D4. At this time the pressure itself changes by PressureJumpHpa.
        public int PressureJumpAtMs
        {
            get { return pressureJumpAtMs; }
            set
            {
                pressureJumpAtMs = value;
                StartAt(value, () =>
                {
                    Announce("pressure_jump_at_ms");
                    PressureHpa += PressureJumpHpa;
                });
            }
        }

        public decimal PressureJumpHpa { get; set; }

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

        // ---- The weather around the sensor ----
        //
        // Every change is written to the log, so the verdict engine can compare what the
        // firmware said with what was really true at that moment.

        public decimal PressureHpa
        {
            get { return pressureHpa; }
            set
            {
                pressureHpa = value;
                LogTruth("pressure_hpa", value);
            }
        }

        public decimal TemperatureC
        {
            get { return temperatureC; }
            set
            {
                temperatureC = value;
                LogTruth("temperature_c", value);
            }
        }

        private void LogTruth(string name, decimal value)
        {
            // Always a decimal point, whatever language the computer is set to.
            this.Log(LogLevel.Info, "truth {0}={1}", name, value.ToString(CultureInfo.InvariantCulture));
        }

        // ---- I2C: Renode's i2c1 calls these three methods ----

        // The firmware wrote bytes: pairs of a register address and its new value (p. 28).
        // A single byte left over is the address that the next read starts at (p. 29).
        public void Write(byte[] data)
        {
            ShowNewestResults();
            for(var i = 0; i + 1 < data.Length; i += 2)
            {
                WriteRegister(data[i], data[i + 1]);
            }
            if(data.Length % 2 == 1)
            {
                pointer = data[data.Length - 1];
            }
        }

        // The firmware wants bytes. The address moves on by itself after each one (p. 29).
        public byte[] Read(int count = 1)
        {
            var result = new byte[count];
            for(var i = 0; i < count; i++)
            {
                result[i] = ReadRegister(pointer);
                pointer++;
            }
            return result;
        }

        // STOP on the bus: from now on a read sees the newest results (p. 20).
        public void FinishTransmission()
        {
            ShowNewestResults();
        }

        // ---- Registers ----

        private byte ReadRegister(byte address)
        {
            if(address == Status)
            {
                return (byte)((phase == Phase.Measuring ? MeasuringBit : 0)
                    | (phase == Phase.Starting ? UpdateBit : 0));
            }
            if(address >= PressureFirst && address < PressureFirst + shown.Length)
            {
                return shown[address - PressureFirst];
            }
            return registers[address];  // an address that is not in the memory map gives 0
        }

        private void WriteRegister(byte address, byte value)
        {
            switch(address)
            {
            case SoftReset:
                if(value == SoftResetWord)
                {
                    Reset();
                }
                break;
            case Control:
                registers[Control] = value;
                if(phase == Phase.Starting || phase == Phase.Measuring)
                {
                    modeWaits = true;  // carried out when this phase ends (p. 17)
                }
                else
                {
                    StartMode();
                }
                break;
            case Config:
                registers[Config] = value;
                if((value & FilterBits) != 0)
                {
                    this.Log(LogLevel.Warning, "The IIR filter is not modelled, so results are not smoothed");
                }
                break;
            // Every other register is read-only (p. 24).
            }
        }

        // A burst read must not mix two measurements, so it reads a copy that does not change
        // while the read is going on (p. 20).
        private void ShowNewestResults()
        {
            Array.Copy(registers, PressureFirst, shown, 0, shown.Length);
        }

        // ---- Measuring: starting -> sleeping -> measuring -> sleeping, or standby ----

        // Do what the mode bits ask for (p. 15, Table 10).
        private void StartMode()
        {
            modeWaits = false;
            if((registers[Control] & ModeBits) == SleepMode)
            {
                phase = Phase.Sleeping;
                timer.Enabled = false;
            }
            else
            {
                Enter(Phase.Measuring, MeasurementTime);
            }
        }

        // The timer calls this at the end of a phase.
        private void FinishPhase()
        {
            if(phase == Phase.Measuring)
            {
                if(!MeasurementFinishes)
                {
                    return;
                }
                if(!frozen)
                {
                    Measure();
                }
                if(!modeWaits && (registers[Control] & ModeBits) == NormalMode)
                {
                    Enter(Phase.Standby, StandbyTimes[registers[Config] >> 5]);
                    return;
                }
                if(!modeWaits)
                {
                    registers[Control] &= 0xFF - ModeBits;  // forced mode ends in sleep mode (p. 15)
                }
            }
            StartMode();
        }

        private void Enter(Phase next, ulong microseconds)
        {
            phase = next;
            timer.Limit = microseconds;
            timer.ResetValue();
            timer.Enabled = true;
        }

        // Table 13 on p. 18 gives times for five settings. These two straight lines go through
        // all five rows, typical and maximum, after rounding to 0.1 ms. The datasheet itself
        // gives no formula.
        private ulong MeasurementTime
        {
            get
            {
                var samples = Samples(PressureSetting) + Samples(TemperatureSetting);
                return MaximumMeasurementTime ? 1825 + 2300 * samples : 1500 + 2000 * samples;
            }
        }

        private int PressureSetting
        {
            get { return Math.Min((registers[Control] >> 2) & 7, 5); }  // 101 and above: x16 (p. 25)
        }

        private int TemperatureSetting
        {
            get { return Math.Min(registers[Control] >> 5, 5); }  // p. 26, Table 22
        }

        // Setting 0 skips the measurement, and 1 to 5 mean 1, 2, 4, 8 and 16 samples.
        private static ulong Samples(int setting)
        {
            return setting == 0 ? 0 : 1UL << (setting - 1);
        }

        // ---- From the weather to raw numbers ----
        //
        // A real sensor gives raw numbers, and the firmware turns them into hPa with the trim
        // values and a formula. The model has to go the other way. So it searches for the raw
        // number that the datasheet's formula turns into the true weather. It uses the
        // floating point formula on p. 44. The firmware uses the integer formula on p. 22, so a
        // mistake in one of them shows up as a wrong pressure.

        private void Measure()
        {
            var temperature = (double)temperatureC;
            var pascals = outOfRange ? TooHighPascals : (double)pressureHpa * 100;

            var rawTemperature = NoResult;
            if(TemperatureSetting != 0)
            {
                rawTemperature = FindRaw(
                    raw => FineTemperature(raw) / 5120,
                    temperature + Noise(TemperatureNoise[TemperatureSetting]));
                rawTemperature = DropMissingBits(rawTemperature, TemperatureSetting);
            }

            var rawPressure = NoResult;
            if(PressureSetting != 0)
            {
                // The pressure element feels the true temperature, not the measured one.
                rawPressure = FindRaw(
                    raw => Pascals(raw, temperature * 5120),
                    pascals + Noise(PressureNoise[PressureSetting]));
                rawPressure = DropMissingBits(rawPressure, PressureSetting);
            }

            StoreRaw(PressureFirst, rawPressure);
            StoreRaw(TemperatureFirst, rawTemperature);
        }

        // Halve the range until one raw number is left. Works for a formula that only rises or
        // only falls.
        private static int FindRaw(Func<int, double> formula, double wanted)
        {
            int low = 0, high = MaximumRaw;
            var rises = formula(high) > formula(low);
            while(high - low > 1)
            {
                var middle = (low + high) / 2;
                if((formula(middle) < wanted) == rises)
                {
                    low = middle;
                }
                else
                {
                    high = middle;
                }
            }
            return low;
        }

        // "t_fine" on p. 44. Divided by 5120 it is the temperature in degrees.
        private static double FineTemperature(int raw)
        {
            var part = raw / 131072.0 - T1 / 8192.0;
            return (raw / 16384.0 - T1 / 1024.0) * T2 + part * part * T3;
        }

        // The pressure formula on p. 44, in pascals.
        private static double Pascals(int raw, double fine)
        {
            var a = fine / 2 - 64000;
            var b = (a * a * P6 / 32768 + a * P5 * 2) / 4 + P4 * 65536.0;
            var c = (1 + (P3 * a * a / 524288 + P2 * a) / 524288 / 32768) * P1;
            var p = (1048576.0 - raw - b / 4096) * 6250 / c;
            return p + (P9 * p * p / 2147483648.0 + p * P8 / 32768 + P7) / 16;
        }

        // x1 gives 16 bits, and every step up gives one more, until 20 bits at x16 (p. 12, 13).
        private static int DropMissingBits(int raw, int setting)
        {
            var missing = 5 - setting;
            return raw >> missing << missing;
        }

        // 20 bits in three bytes, high byte first (p. 26, 27).
        private void StoreRaw(int address, int raw)
        {
            registers[address] = (byte)(raw >> 12);
            registers[address + 1] = (byte)(raw >> 4);
            registers[address + 2] = (byte)(raw << 4);
        }

        // Real readings are never perfectly still. These numbers come from a fixed sequence, so
        // every run is identical, and their spread is the RMS noise in the datasheet.
        private double Noise(double rms)
        {
            noise = noise * 1103515245 + 12345;
            var evenly = ((noise >> 16) & 0x7FFF) / 16383.5 - 1;  // from -1 to 1
            return evenly * Math.Sqrt(3) * rms;
        }

        // ---- Faults that start during the run (the same as in HMC5883L.cs) ----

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

        // ---- Faults on the bus (the same method as in HMC5883L.cs) ----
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
                    transferRefused = ((value >> 1) & 0x7F) == OwnAddress && Refuses();
                    if(transferRefused)
                    {
                        // Renode's controller reports a missing answer for an empty address.
                        acknowledgeFailed = true;
                        return EmptyAddress << 1;
                    }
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

        private bool Refuses()
        {
            if(!SensorPresent)
            {
                return true;
            }
            if(refuseNext)
            {
                refuseNext = false;
                Announce("nack_at_ms");
                return true;
            }
            return false;
        }

        private enum Phase { Starting, Sleeping, Measuring, Standby }

        private Phase phase;
        private bool modeWaits;  // the mode bits were written while the sensor was busy
        private byte pointer;
        private uint noise = 1;

        private decimal pressureHpa = 1013.25m;  // our own starting weather
        private decimal temperatureC = 25;

        private bool sensorPresent = true;
        private int nackAtMs = Never;
        private int busBusyAtMs = Never;
        private int outOfRangeAtMs = Never;
        private int freezeAtMs = Never;
        private int pressureJumpAtMs = Never;
        private int resetAtMs = Never;

        private bool refuseNext;
        private bool busHeld;
        private bool outOfRange;
        private bool frozen;

        private bool watching;
        private bool addressComesNext;
        private bool transferRefused;
        private bool acknowledgeFailed;

        private readonly IMachine machine;
        private readonly byte[] registers = new byte[256];
        private readonly byte[] shown = new byte[6];  // the data registers as a read sees them
        private readonly LimitTimer timer;

        private const int Never = -1;
        private const uint OwnAddress = 0x76;    // p. 28: SDO connected to GND
        private const uint EmptyAddress = 0x7F;  // no board description puts anything here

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

        // Register addresses (p. 24, Table 18).
        private const int TrimFirst = 0x88;
        private const int ChipId = 0xD0;
        private const byte SoftReset = 0xE0;
        private const byte Status = 0xF3;
        private const byte Control = 0xF4;
        private const byte Config = 0xF5;
        private const int PressureFirst = 0xF7;
        private const int TemperatureFirst = 0xFA;

        private const byte SoftResetWord = 0xB6;  // p. 24
        private const int MeasuringBit = 1 << 3;  // p. 25, Table 19
        private const int UpdateBit = 1 << 0;
        private const byte ModeBits = 3;          // p. 25, Table 20
        private const int SleepMode = 0;          // p. 15, Table 10. 1 and 2 are forced mode
        private const int NormalMode = 3;
        private const int FilterBits = 7 << 2;    // p. 26, Table 23

        private const int NoResult = 0x80000;     // p. 12, 13 and 24
        private const int MaximumRaw = 0xFFFFF;   // 20 bits (p. 20)
        private const double TooHighPascals = 120000;  // the range ends at 110000 Pa (p. 7)

        private const ulong MicrosecondsPerSecond = 1000000;
        // The start-up time on p. 8. The datasheet does not say how long "im_update" is 1, so
        // using this time for it is our choice.
        private const ulong StartUpTime = 2000;

        // Standby time in microseconds (p. 17, Table 11).
        private static readonly ulong[] StandbyTimes =
            { 500, 62500, 125000, 250000, 500000, 1000000, 2000000, 4000000 };

        // RMS noise for the settings 1 to 5 with the filter off (p. 15, Tables 8 and 9).
        private static readonly double[] PressureNoise = { 0, 3.3, 2.6, 2.1, 1.6, 1.3 };        // Pa
        private static readonly double[] TemperatureNoise = { 0, 0.005, 0.004, 0.003, 0.003, 0.002 };  // degrees

        // The trim values of the worked example on p. 23. Every real part has its own.
        private const int T1 = 27504, T2 = 26435, T3 = -1000;
        private const int P1 = 36477, P2 = -10685, P3 = 3024, P4 = 2855, P5 = 140;
        private const int P6 = -7, P7 = 15500, P8 = -14600, P9 = 6000;
        private static readonly int[] Trim = { T1, T2, T3, P1, P2, P3, P4, P5, P6, P7, P8, P9 };  // p. 21
    }
}
