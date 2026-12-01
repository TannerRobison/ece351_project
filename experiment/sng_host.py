"""Host side of the SNG experiment: the UART protocol, and a bit-exact model.

Board talks to experiment_top over the Nexys 4 DDR's USB-UART. Emulator
computes the same five counts in Python from the same LUTs, LFSR taps,
shuffle maps, and seeds, so it matches the hardware exactly. It stands in for
the board when none is connected and checks the board's replies when one is.

Protocol (sng_controller.md), 115200 baud 8N1:
    request:  A5, then 7 little-endian uint16: code A, B, S, seed A, B, S, L
    response: 5 little-endian uint16: count a, b, s, a&b, mux
"""
import struct
import time
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parent.parent
LUT_DIR = REPO / "Python_Code"

FULL_SCALE = 65535      # T / FULL_SCALE is the encoded probability
PERIOD = 65535          # LFSR period, 2^16 - 1
NUM_CODES = 2048
MAX_LENGTH = 65535      # 16-bit L field and counters
START_BYTE = 0xA5
BAUD = 115200

NAMES = ("a", "b", "s")

# Per-SNG LFSR settings, from sng_experiment.sv.
TAPS = {"a": 0xB400, "b": 0xD008, "s": 0x8016}
SHUFFLE_MAP = {
    "a": 0x02A8_D316_79CE_4F5B,
    "b": 0xB649_A320_17F5_DEC8,
    "s": 0x809E_B7DF_C3A1_6524,
}

# Switching model, from Python_Code/switchingmodel.py.
V_MIN, V_MAX = 1.4, 4.0
DELTA_T = 0.001
TAU_0 = 2.69e5
V_0 = 0.163
DEVICES = {
    "a": {"tau_0": TAU_0,        "v_0": V_0},
    "b": {"tau_0": TAU_0 * 1.02, "v_0": V_0 * 0.99},
    "s": {"tau_0": TAU_0 * 0.98, "v_0": V_0 * 1.01},
}
VOLTAGES = np.linspace(V_MIN, V_MAX, NUM_CODES)


def switching_probability(voltage, tau_0, v_0, delta_t=DELTA_T):
    """P_switch(V) = 1 - exp(-delta_t / tau(V)), tau(V) = tau_0 exp(-V / v_0)."""
    tau = tau_0 * np.exp(-voltage / v_0)
    return -np.expm1(-delta_t / tau)


def model_probability(name):
    """P_switch for every voltage code of one device, before quantizing."""
    return switching_probability(VOLTAGES, **DEVICES[name])


def read_lut(name):
    """Thresholds T[0..2047] from Python_Code/lut_<name>.mem."""
    path = LUT_DIR / f"lut_{name}.mem"
    values = np.array([int(line, 16) for line in path.read_text().split()], dtype=np.int64)
    if len(values) != NUM_CODES or values.min() < 0 or values.max() > FULL_SCALE:
        raise ValueError(f"{path} must hold {NUM_CODES} thresholds 0000-FFFF")
    return values


def load_luts():
    """All three LUTs, checked against the switching model they came from.

    If someone regenerates the .mem files with other device parameters, the
    model probabilities here would no longer be the right reference for the
    encoding error, so stop instead of reporting wrong numbers.
    """
    luts = {name: read_lut(name) for name in NAMES}
    for name in NAMES:
        expected = np.rint(model_probability(name) * FULL_SCALE).astype(np.int64)
        if not np.array_equal(expected, luts[name]):
            raise ValueError(f"lut_{name}.mem doesn't match DEVICES['{name}'] in sng_host.py")
    return luts


def nearest_code(lut, probability):
    """Voltage code whose threshold encodes the probability closest to the target."""
    return int(np.argmin(np.abs(lut / FULL_SCALE - probability)))


def encode_request(codes, seeds, length):
    if not 1 <= length <= MAX_LENGTH:
        raise ValueError(f"L must be 1-{MAX_LENGTH}")
    if any(not 0 <= c < NUM_CODES for c in codes):
        raise ValueError(f"codes must be 0-{NUM_CODES - 1}")
    return struct.pack("<B7H", START_BYTE, *codes, *seeds, length)


def decode_response(reply):
    return struct.unpack("<5H", reply)


class Emulator:
    """Bit-exact model of sng_experiment.

    Each LFSR's whole period is computed once. Seeding just picks where in
    that period the run starts: the first sample uses the seeded state, and
    each later sample is one step further, as in the RUN state.
    """

    def __init__(self, luts):
        self.luts = luts
        self.r_seq = {}
        self.position = {}
        for name in NAMES:
            states = self._lfsr_states(TAPS[name])
            self.r_seq[name] = self._shuffle(states, SHUFFLE_MAP[name])
            position = np.zeros(1 << 16, dtype=np.int64)
            position[states] = np.arange(PERIOD)
            self.position[name] = position

    @staticmethod
    def _lfsr_states(taps):
        """States of the Fibonacci LFSR in lfsr_shuffle.sv, starting from 1."""
        states = np.empty(PERIOD, dtype=np.int64)
        state = 1
        for n in range(PERIOD):
            states[n] = state
            feedback = (state & taps).bit_count() & 1
            state = ((state << 1) & 0xFFFF) | feedback
        if state != 1 or len(np.unique(states)) != PERIOD:
            raise AssertionError(f"taps {taps:04X} are not maximal length")
        return states

    @staticmethod
    def _shuffle(states, shuffle_map):
        """r[i] = state[digit i of SHUFFLE_MAP], digit 0 being the lowest."""
        r = np.zeros_like(states)
        for i in range(16):
            source = (shuffle_map >> (4 * i)) & 0xF
            r |= ((states >> source) & 1) << i
        return r

    def streams(self, codes, seeds, length):
        """The a, b, s bit streams for one run, as boolean arrays."""
        bits = []
        for name, code, seed in zip(NAMES, codes, seeds):
            start = self.position[name][seed or 1]  # the LFSR loads 0 as 1
            r = self.r_seq[name][(start + np.arange(length)) % PERIOD]
            bits.append(r <= self.luts[name][code])
        return bits

    def run(self, codes, seeds, length):
        encode_request(codes, seeds, length)  # same range checks as the board
        a, b, s = self.streams(codes, seeds, length)
        product = a & b
        scaled_sum = np.where(s, b, a)
        return tuple(int(x.sum()) for x in (a, b, s, product, scaled_sum))


class Board:
    """experiment_top over a serial port.

    A dropped or garbled byte leaves the controller waiting for the rest of a
    request, so on a timeout wait out its 10 ms receive timeout, flush, and
    send the request again.
    """

    def __init__(self, port, timeout=0.5, retries=3):
        import serial

        self.serial = serial.Serial(port, BAUD, timeout=timeout, write_timeout=timeout)
        self.retries = retries
        time.sleep(0.05)
        self.serial.reset_input_buffer()

    def run(self, codes, seeds, length):
        request = encode_request(codes, seeds, length)
        for _ in range(self.retries):
            self.serial.write(request)
            reply = self.serial.read(10)
            if len(reply) == 10:
                counts = decode_response(reply)
                if max(counts) <= length:
                    return counts
            time.sleep(0.03)
            self.serial.reset_input_buffer()
        raise TimeoutError(
            f"No valid reply after {self.retries} tries. Check the port, that "
            "experiment_top.bit is programmed, and press CPU_RESET."
        )

    def close(self):
        self.serial.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
