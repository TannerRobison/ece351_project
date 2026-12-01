"""Run the encoding-accuracy and arithmetic-error sweeps from the report.

Each run sends one request to experiment_top and saves the five counts as a
row of a CSV in results/. experiment/plot.py turns those CSVs into the
metrics and figures.

    python experiment/sweep.py selftest
    python experiment/sweep.py check      --port COM5
    python experiment/sweep.py encoding   --port COM5
    python experiment/sweep.py arithmetic --port COM5

Use --emulate in place of --port to run on the Python model instead of the
board. Board replies are compared with the model as they come in; the
hardware is deterministic, so any mismatch means a link or hardware problem.

Speed: the Nexys 4 DDR's FTDI chip holds short replies for its latency
timer, 16 ms by default, which dominates each run. Setting it to 1 ms makes
the sweeps several times faster:
    Windows: Device Manager > Ports > USB Serial Port > Port Settings >
             Advanced > Latency Timer (msec) = 1
    Linux:   echo 1 | sudo tee /sys/bus/usb-serial/devices/ttyUSB1/latency_timer
"""
import argparse
import csv
import sys
import time
from pathlib import Path

import numpy as np

from sng_host import Board, Emulator, MAX_LENGTH, NUM_CODES, REPO, load_luts, nearest_code

RESULTS = REPO / "results"

# L = 2^4 .. 2^15 from the proposal, plus one full LFSR period.
DEFAULT_LENGTHS = [2 ** n for n in range(4, 16)] + [MAX_LENGTH]

COLUMNS = ["L", "code_a", "code_b", "code_s", "seed_a", "seed_b", "seed_s",
           "count_a", "count_b", "count_s", "count_mul", "count_add"]


def random_seeds(rng):
    return tuple(int(x) for x in rng.integers(1, 1 << 16, size=3))


class Runner:
    """Sends runs to the board or the emulator and writes each one to a CSV."""

    def __init__(self, target, emulator, out_path, verify):
        self.target = target
        self.emulator = emulator
        self.verify = verify and target is not emulator
        self.mismatches = 0
        self.runs = 0
        out_path.parent.mkdir(parents=True, exist_ok=True)
        self.file = out_path.open("w", newline="")
        self.writer = csv.writer(self.file)
        self.writer.writerow(COLUMNS)
        print(f"Writing {out_path}")

    def run(self, codes, seeds, length):
        counts = self.target.run(codes, seeds, length)
        if self.verify:
            expected = self.emulator.run(codes, seeds, length)
            if counts != expected:
                self.mismatches += 1
                if self.mismatches <= 5:
                    print(f"\nMISMATCH codes={codes} seeds={seeds} L={length}: "
                          f"board {counts}, model {expected}")
        self.writer.writerow([length, *codes, *seeds, *counts])
        self.runs += 1
        return counts

    def close(self):
        self.file.close()
        if self.verify:
            print(f"{self.runs} runs, {self.mismatches} differed from the model")


def progress(done, total, start):
    elapsed = time.monotonic() - start
    remaining = elapsed / done * (total - done)
    print(f"\r{done}/{total} runs, {elapsed:.0f} s elapsed, ~{remaining:.0f} s left",
          end="", flush=True)


def sweep_encoding(runner, luts, rng, lengths, code_step):
    """Every voltage code at every L, with fresh random seeds per run.

    All three SNGs get the same code, so one run measures A, B, and S.
    """
    codes = range(0, NUM_CODES, code_step)
    total = len(lengths) * len(codes)
    start = time.monotonic()
    for length in lengths:
        for code in codes:
            runner.run((code, code, code), random_seeds(rng), length)
            if runner.runs % 64 == 0:
                progress(runner.runs, total, start)
    progress(runner.runs, total, start)
    print()


def sweep_arithmetic(runner, luts, rng, lengths, trials):
    """Random operand pairs at every L, with S at its code closest to 0.5.

    The same operand pairs are reused at every L so the lengths compare
    like for like; seeds are fresh for every run. Operand codes come from
    each device's own LUT, so the error is the stochastic computation's, not
    device variation's.
    """
    code_s = nearest_code(luts["s"], 0.5)
    targets = rng.uniform(0, 1, size=(trials, 2))
    pairs = [(nearest_code(luts["a"], pa), nearest_code(luts["b"], pb)) for pa, pb in targets]
    total = len(lengths) * trials
    start = time.monotonic()
    for length in lengths:
        for code_a, code_b in pairs:
            runner.run((code_a, code_b, code_s), random_seeds(rng), length)
            if runner.runs % 64 == 0:
                progress(runner.runs, total, start)
    progress(runner.runs, total, start)
    print()


def selftest(emulator):
    """Emulator against the reference counts in tb_sng_experiment.sv."""
    codes, seeds = (1370, 1450, 1363), (0xACE1, 0x1D2C, 0x5EED)
    cases = [(1, (0, 1, 1, 0, 1)),
             (19, (11, 16, 5, 9, 13)),
             (65535, (37924, 56045, 32682, 32465, 46939))]
    ok = True
    for length, expected in cases:
        got = emulator.run(codes, seeds, length)
        ok &= got == expected
        print(f"L={length}: {got} {'ok' if got == expected else f'expected {expected}'}")
    print("PASS" if ok else "FAIL")
    return ok


def check(board, emulator, rng):
    """Board bring-up: the testbench's cases plus random runs, against the model."""
    cases = [((1370, 1450, 1363), (0xACE1, 0x1D2C, 0x5EED), length)
             for length in (1, 19, 65535)]
    cases += [(tuple(int(c) for c in rng.integers(0, NUM_CODES, size=3)),
               random_seeds(rng), int(rng.integers(1, MAX_LENGTH + 1)))
              for _ in range(20)]
    failures = 0
    for codes, seeds, length in cases:
        got = board.run(codes, seeds, length)
        expected = emulator.run(codes, seeds, length)
        if got != expected:
            failures += 1
            print(f"FAIL codes={codes} seeds={seeds} L={length}: "
                  f"board {got}, model {expected}")
    start = time.monotonic()
    for _ in range(50):
        board.run((1342, 1320, 1363), random_seeds(rng), 1024)
    per_run = (time.monotonic() - start) / 50
    print(f"{len(cases) - failures}/{len(cases)} runs matched the model, "
          f"{per_run * 1000:.1f} ms per run at L=1024")
    print("PASS" if failures == 0 else "FAIL")
    return failures == 0


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["selftest", "check", "encoding", "arithmetic"])
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--port", help="serial port, e.g. COM5 or /dev/ttyUSB1")
    source.add_argument("--emulate", action="store_true", help="use the Python model")
    parser.add_argument("--lengths", type=int, nargs="+", default=DEFAULT_LENGTHS,
                        help="bitstream lengths L (default 2^4..2^15 and 65535)")
    parser.add_argument("--code-step", type=int, default=1,
                        help="encoding: sweep every Nth voltage code (default 1)")
    parser.add_argument("--trials", type=int, default=256,
                        help="arithmetic: operand pairs per L (default 256)")
    parser.add_argument("--rng-seed", type=int, default=351,
                        help="seed for operands and LFSR seeds (default 351)")
    parser.add_argument("--out", type=Path, help="CSV path (default results/<command>_<board|emulated>.csv)")
    parser.add_argument("--no-verify", action="store_true",
                        help="don't compare board replies with the model")
    args = parser.parse_args()

    if any(not 1 <= length <= MAX_LENGTH for length in args.lengths):
        parser.error(f"lengths must be 1-{MAX_LENGTH}")
    if args.command in ("check", "encoding", "arithmetic") and not (args.port or args.emulate):
        parser.error("give --port or --emulate")
    if args.command == "check" and args.emulate:
        parser.error("check compares the board with the model, so it needs --port")

    luts = load_luts()
    emulator = Emulator(luts)
    rng = np.random.default_rng(args.rng_seed)

    if args.command == "selftest":
        sys.exit(0 if selftest(emulator) else 1)

    if args.emulate:
        target = emulator
    else:
        target = Board(args.port)

    try:
        if args.command == "check":
            sys.exit(0 if check(target, emulator, rng) else 1)

        tag = "emulated" if args.emulate else "board"
        out = args.out or RESULTS / f"{args.command}_{tag}.csv"
        runner = Runner(target, emulator, out, verify=not args.no_verify)
        try:
            if args.command == "encoding":
                sweep_encoding(runner, luts, rng, args.lengths, args.code_step)
            else:
                sweep_arithmetic(runner, luts, rng, args.lengths, args.trials)
        finally:
            runner.close()
    finally:
        if target is not emulator:
            target.close()


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        raise SystemExit(str(error))
