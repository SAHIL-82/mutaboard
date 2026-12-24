// HMC5883L three-axis magnetometer for Renode.
//
// Page numbers are the Honeywell HMC5883L datasheet, Form 900405 Rev C.
// The facts, and what this model leaves out, are in datasheets/hmc5883l.md.
//
// Two switches turn this one model into different real parts:
//   OutputLock          (variant V1) does reading only some axes block new data?
//   StatusRegisterWorks (variant V3) does the status register report anything?

using System;
using Antmicro.Renode.Core;
using Antmicro.Renode.Logging;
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
            timer = new LimitTimer(machine.ClockSource, TimerFrequency, this, "measurement",
                workMode: WorkMode.OneShot, eventEnabled: true);
            timer.LimitReached += FinishMeasurement;
            HeadingDeg = 0;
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

        // ---- The magnetic field around the sensor, in nanotesla (1 gauss = 100000) ----

        public int MagneticFluxDensityX { get; set; }
        public int MagneticFluxDensityY { get; set; }
        public int MagneticFluxDensityZ { get; set; }

        // Points a fixed horizontal field so that atan2(Y, X) gives this heading.
        public decimal HeadingDeg
        {
            get { return headingDeg; }
            set
            {
                headingDeg = value;
                var radians = (double)value * Math.PI / 180;
                MagneticFluxDensityX = (int)Math.Round(HorizontalField * Math.Cos(radians));
                MagneticFluxDensityY = (int)Math.Round(HorizontalField * Math.Sin(radians));
            }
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
            if(address > Mode)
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
                RunTimer(2 * TicksPerMeasurement);  // first result after 2 periods (p. 14)
                break;
            case SingleMode:
                RunTimer(SingleMeasurementTicks);
                break;
            }
        }

        // The timer calls this when a measurement is ready.
        private void FinishMeasurement()
        {
            if(IsLocked)
            {
                // The new measurement is lost, and the old data stays.
                this.DebugLog("Output locked, measurement dropped");
            }
            else
            {
                Store(DataFirst, MagneticFluxDensityX);
                Store(DataFirst + 2, MagneticFluxDensityZ);  // the order is X, Z, Y (p. 11)
                Store(DataFirst + 4, MagneticFluxDensityY);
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
            var counts = (int)Math.Round((double)nanotesla * gain / NanoteslaPerGauss);
            if(counts < -2048 || counts > 2047)
            {
                counts = -4096;  // too strong to measure (p. 15)
            }
            registers[address] = (byte)(counts >> 8);
            registers[address + 1] = (byte)counts;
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

        private readonly byte[] registers = new byte[13];
        private readonly LimitTimer timer;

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
