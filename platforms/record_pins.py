# Adds the Renode command "record_pins": write every GPIO pin change to the log.
# Renode runs this file with its own Python 2, not with the project's Python 3.

from Antmicro.Renode.Logging import Logger, LogLevel


def _watch(port, number, name):
    def changed(state):
        Logger.Log(port, LogLevel.Info, "pin %s=%d" % (name, 1 if state else 0))

    port.Connections[number].AddStateChangedHook(changed)


def mc_record_pins():
    for letter in "ABCDEFGHI":
        port = monitor.Machine["sysbus.gpioPort" + letter]
        for number in port.Connections.Keys:
            if number >= 0:
                _watch(port, number, "P%s%d" % (letter, number))
