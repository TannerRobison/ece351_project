# Tanner's Design Log

## 2026-11-01: LFSR with bit shuffle

Log written with Claude Code (Opus 5.5) from the committed RTL.

### Goal

Build the random source for each SNG: the LFSR and "pi" blocks in Fig. 1 of
the proposal. It stands in for the memristor's intrinsic randomness and feeds
R to the comparator, which outputs 1 when R <= T.

### Files added

| File | Purpose |
|---|---|
| `sv_code/lfsr_shuffle.sv` | 16-bit Fibonacci LFSR followed by a fixed bit permutation |

### Design decisions

- **16 bits, fixed.** Matches the 16-bit LUT thresholds, so R and T compare
  directly with no scaling.
- **Fibonacci form.** Each step ANDs the state with `TAPS`, XOR-reduces the
  result to one feedback bit, shifts left, and puts the feedback in bit 0.
  `TAPS` is a parameter, so each SNG can use its own polynomial.
- **Maximal length.** The LFSR visits all 65,535 nonzero states once per
  period. Over one period, exactly T of the values 1..65,535 satisfy R <= T,
  so the fraction of 1s is exactly T / 65,535. This sets the LUT scaling,
  T = round(P * 65,535).
- **One polynomial per SNG.** LFSRs that share a polynomial produce shifted
  copies of the same sequence, which correlates their streams. Each SNG
  gets different taps:

  | SNG | TAPS | Polynomial | SHUFFLE_MAP |
  |---|---|---|---|
  | A | `16'hB400` | x^16 + x^14 + x^13 + x^11 + 1 | `64'h02A8_D316_79CE_4F5B` |
  | B | `16'hD008` | x^16 + x^15 + x^13 + x^4 + 1 | `64'hB649_A320_17F5_DEC8` |
  | S | `16'h8016` | x^16 + x^5 + x^3 + x^2 + 1 | `64'h809E_B7DF_C3A1_6524` |

- **Bit shuffle.** Consecutive Fibonacci states are the previous state shifted
  by one bit, so raw values are strongly related from cycle to cycle. Output
  bit r[i] is wired to the state bit named by the i-th hex digit of
  `SHUFFLE_MAP`. It is a constant, so it synthesizes to wiring with no logic.
  A permutation only reorders bits, so R still covers every nonzero value
  once per period and the exact-count property holds.
- **Compile-time check.** A function walks the 16 hex digits and marks each
  bit index it sees. If any index is repeated or missing, elaboration stops
  with `$error`, instead of silently producing a biased R.
- **Seed 0 maps to 1.** The all-zeros state locks the LFSR up, so loading a
  zero seed loads 1. Reset also loads 1.
- **Control priority rst > load > en.** `load` seeds the LFSR for a new run;
  `en` steps it once per stream bit; otherwise the state holds, so a paused
  stream stays frozen.

### Verification

Covered by `tb_sng.sv` (2026-11-03 entry): the full-period count checks fail
unless every LFSR is maximal length and every shuffle is a valid permutation.

### Later finding (2026-12-01)

In the bit-exact Python model, the shuffle barely changes the single-stream
encoding error. With consecutive LFSR states, the RMS error is about 1.4x an
ideal random bitstream with or without the shuffle (1.29-1.41x shuffled,
1.38-1.42x identity map, L = 16-4096). The same values in random order give
1.00x. The remaining correlation comes from consecutive states sharing 15 of
16 bits.

## 2026-11-03: Threshold LUT

Log written with Claude Code (Opus 5.5) from the committed RTL.

### Goal

Store each device's switching curve on the FPGA: the "LUT" and "T" blocks in
Fig. 1. The voltage code addresses the table, and the output is the threshold
T for that code.

### Files added

| File | Purpose |
|---|---|
| `sv_code/sng_lut.sv` | 2048 x 16 ROM loaded from a `.mem` file, with a registered read |

### Design decisions

- **Contents from Ren's model.** Entry k is T_k = round(P_switch(V_k) * 65,535)
  from `Python_Code/switchingmodel.py`. `LUT_FILE` picks the file, so each SNG
  loads its own `lut_a/b/s.mem` to emulate device-to-device variation.
- **`$readmemh` at elaboration.** In Vivado this becomes the block RAM's
  initial contents in the bitstream. In simulation it runs once at time 0.
  Nothing writes the array, so it behaves as a ROM.
- **Registered read with enable.** `data` updates only on a clock edge with
  `rd_en` high. That is the form Vivado maps to block RAM (2048 x 16 =
  32 Kbit, one block per SNG) instead of LUT logic.
- **The output register is the T latch.** With `rd_en` low, `data` holds, so
  T stays fixed for the whole run even if the code input changes. No separate
  threshold register is needed.
- **Parameterized size.** `DEPTH` and `WIDTH` default to 2048 and 16, and the
  address width is `$clog2(DEPTH)`, so an 11-bit code indexes the table.

### Verification

Covered by `tb_sng.sv`: after every load, each SNG's threshold must equal the
entry in its own `.mem` file, read independently by the testbench.

## 2026-11-03: SNG module and testbench

Log written with Claude Code (Opus 5.5) from the committed RTL.

### Goal

Combine the LUT, LFSR with shuffle, and Ivan's comparator into one complete
stochastic number generator: one gray "SNG" box in Fig. 1. Its output is a
stream whose fraction of 1s approximates P_switch(V_k) = T / 65,535.

### Files added

| File | Purpose |
|---|---|
| `sv_code/sng.sv` | One SNG: `sng_lut` -> T, `lfsr_shuffle` -> R, `sng_comparator` -> R <= T |
| `sv_code/tb_sng.sv` | Self-checking testbench with all three SNGs |
| `sv_code/tb_sng.gtkw` | Saved GTKWave view for the testbench's waveform |

### Design decisions

- **Interface built for the control FSM.**
  - `load` is both the LUT's read enable and the LFSR's seed load, so T is
    latched and the LFSR seeded on the same clock edge (the FSM's LOAD state).
  - `en` steps the LFSR once per stream bit (the RUN state).
- **Combinational output.** `stoch_bit` comes straight from the comparator, so
  it is valid in the cycle right after `load`, before the first step. The
  first counted bit uses the seeded state.
- **`threshold` is an output.** The latched T is exposed so a top level can
  show or check it without reaching into the hierarchy.
- **Reset only touches the LFSR.** T lives in the block RAM output register,
  which a load always refreshes before a run.
- **Per-SNG settings are parameters.** `LUT_FILE`, `TAPS`, and `SHUFFLE_MAP`
  default to SNG A's settings; the header lists all three.

### Testbench

`tb_sng.sv` builds SNG A, B, and S with their real LUT files, taps, and
shuffles. They share `clk`, `rst`, `load`, and `en`, as they will under the
FSM. Tasks `load_all` and `run` emulate the FSM's LOAD and RUN states. Seeds
are `ACE1`, `1D2B`, and `7F31`. Inputs change on the falling edge.

| Test | What it checks |
|---|---|
| 1. Full period | For codes 0, 512, 1024, 1342, 1500, 1800, and 2047, the count of 1s over 65,535 steps equals T exactly on all three SNGs |
| 2. Short stream | At L = 1024 with code 1342, each SNG's fraction of 1s is within 0.07 of T / 65,535 (4 sigma at p = 0.5 is about 0.0625) |
| 3. Reload | Recording 64 bits, wandering off, loading another code, then reloading the original code and seed repeats the same 64 bits |
| 4. Freeze | With `en` low, R holds for 10 clocks |

Code 1342 is found by searching LUT A for the entry closest to 32,767, the
same way `switchingmodel.py` picks its 0.5 code.

Full-period thresholds checked in test 1 (hex, A / B / S):

| Code | T_A | T_B | T_S |
|---|---|---|---|
| 0 | 0001 | 0001 | 0001 |
| 512 | 0047 | 004F | 0040 |
| 1024 | 0E80 | 10BB | 0C9B |
| 1342 | 803A | 8FE7 | 71B3 |
| 1500 | E850 | F165 | DCE7 |
| 1800 | FFFF | FFFF | FFFF |
| 2047 | FFFF | FFFF | FFFF |

Any failure stops with `$fatal`. Result: PASS.

Waveforms: `+wave` dumps `tb_sng.fst`, and `sv_code/tb_sng.gtkw` opens it at
the start of test 2 with each SNG's code, seed, threshold, LFSR state, R, and
output bit. A `test_id` signal marks which test is running.

## 2026-11-09: Nexys 4 DDR top level, constraints, and 7-segment readout

Written with Claude Code (Opus 5.5).

### Goal

Put one SNG on the Digilent Nexys 4 DDR (`xc7a100tcsg324-1`) so it can be
demonstrated with only the board's switches, buttons, LEDs, and display. The
design itself (`sng.sv` and its submodules) is unchanged. Everything new is a
wrapper around it.

### Files added

| File | Purpose |
|---|---|
| `sv_code/nexys4ddr_top.sv` | Board top level: input synchronizers, slow tick, one `sng` instance, ones counter, output wiring |
| `sv_code/seven_seg.sv` | 8-digit hex driver for the seven-segment display |
| `constraints/nexys4ddr.xdc` | Pin locations, I/O standards, 100 MHz clock, false paths on async inputs |

### Board mapping

| Board | Signal | Notes |
|---|---|---|
| `SW[10:0]` | `code` | voltage code, indexes the LUT |
| `BTNC` | `load` | latch T and reseed the LFSR |
| `SW[15]` | run | 1 = LFSR steps, 0 = paused |
| `SW[14]` | speed | 0 = 4 Hz tick, 1 = one bit per 100 MHz clock |
| `CPU_RESETN` | `rst` | active-low button, inverted to the core's active-high reset |
| `LED[15:0]` | `threshold` | latched T |
| `LED16_R` | `stoch_bit` | registered before the pin |
| 7-seg, left 4 digits | T in hex | same value as the LEDs |
| 7-seg, right 4 digits | count of 1s in hex | see "Ones counter" below |
| `SW[13:11]` | unused | |

### Design decisions

- **One SNG (A settings).** `LUT_FILE`, `TAPS`, and `SHUFFLE_MAP` are top-level
  parameters, so B or S can be swapped in by changing the defaults.
- **Fixed seed.** `SEED = 16'hACE1` is a parameter. 16 switches aren't enough
  for an 11-bit code and a 16-bit seed.
- **Synchronizers.** Every button and switch goes through a 2-FF synchronizer
  (`ASYNC_REG`), and the XDC sets false paths on those inputs. The switch bus
  is synchronized bit by bit. That's fine because a held `load` relatches
  every cycle, so T settles on the final code.
- **No debounce on BTNC.** Holding `load` high is harmless, since it just
  reloads the same T and seed. As a side effect, the stream is frozen while
  the button is down and starts on release.
- **`en` = run AND (fast OR tick).** The slow tick is a counter that pulses
  every `TICK_DIV = 25_000_000` clocks, giving 4 Hz, so single stream bits are
  visible on `LED16_R`. Fast mode steps every clock, so the LED's brightness
  tracks T / 65535.
- **Ones counter.** Counts stream bits (cycles with `en` high) and how many are
  1. A window is 65,535 bits, which is one full LFSR period. Over a full
  period every nonzero R appears exactly once, so the ones count equals T
  exactly. That makes the display a built-in pass/fail check.
  - Fast mode shows the last complete window. A new one finishes every
    0.65 ms, so the reading is steady.
  - Slow mode shows the running count since the last load. A full window would
    take about 4.5 hours at 4 Hz.
  - `load` and `rst` clear the counters.
- **Seven-segment driver.** Free-running counter, with its top 3 bits
  selecting the digit: 1.3 ms per digit, about 95 Hz refresh. Segments and
  anodes are active low. Outputs are registered. The decimal point on digit 4
  separates T from the count.
- **`.mem` files.** Not copied. The top passes the bare filename
  `"lut_a.mem"`, and `Python_Code/lut_*.mem` are added to the Vivado project
  as design sources so the name resolves (see `lut_to_fpga.md`).

### Verification (Verilator, before hardware)

- Lint is clean except for intentional items: `SW[13:11]` unused, and the
  initial value on `refresh_cnt`.
- Simulation with `TICK_DIV` shortened to 10:
  - Load at code 1500 gives LEDs `E850`, matching `lut_a.mem[1500]`.
  - Slow mode gives 20 `en` pulses in 200 cycles.
  - Fast mode, ones in one full window:

    | Code | T | Window count | Display |
    |---|---|---|---|
    | 0 | 0001 | 0001 | `0001.0001` |
    | 1342 | 803A | 803A | `803A.803A` |
    | 1500 | E850 | E850 | `E850.E850` |
    | 2047 | FFFF | FFFF | `FFFF.FFFF` |

### Vivado bring-up

- **First bitstream attempt failed DRC** (`NSTD-1` and `UCIO-1`, 48 ports
  without a pin or I/O standard). The listed ports (`code`, `seed`,
  `threshold`, ...) were `sng`'s, so Vivado had built `sng` as the top.
  - Fix: add `nexys4ddr_top.sv` and `seven_seg.sv` to the design sources,
    **Set as Top** on `nexys4ddr_top`, and resynthesize.
  - Don't downgrade those DRCs to warnings. That gives random pin assignments.
- **Hit merge conflicts on `git pull`** on another clone. Resolved there.

### Board test procedure

1. All switches down, press CPU_RESET.
2. Set a code on `SW[10:0]` and press BTNC. The LEDs and the left display
   half should show T (table above). The LEDs should change only on BTNC.
3. `SW[15]` up (slow mode). `LED16_R` blinks with probability T / 65535: always
   on at 2047, almost never at 0, about half the time at 1342. The right half
   of the display counts up.
4. `SW[14]` up as well (fast mode). The two halves of the display should match
   exactly, and the brightness of `LED16_R` follows T.

### Open items

- [ ] Check `SW[8]`/`SW[9]` I/O standards against Digilent's master XDC.
  They're set to `LVCMOS18` (pins T8/U8 are in a 1.8 V bank), which differs
  from the original handoff's `LVCMOS33`. If implementation reports a bank
  voltage error, switch them to `LVCMOS33`.
- [ ] Check the seven-segment pins against the master XDC. They were taken
  from memory.
- [ ] Rerun synthesis with `nexys4ddr_top` as top. Check that the log has no
  `Synth 8-4445` (`.mem` not found) and that utilization shows 1 RAMB36 for
  the LUT.
- [ ] Run the board test procedure above.
- [ ] Possibly add a `.gitignore` for Vivado project output (`*.runs/`,
  `*.cache/`, `.Xil/`, ...) to avoid future merge conflicts on generated files.

## 2026-11-09 (later): all three SNGs + AND/MUX on the board

Written with Claude Code (Opus 5.5).

### Goal

Show the full datapath from the report on the board instead of SNG A alone.
- SNG A and SNG B make the operand streams a and b.
- SNG S makes the MUX select s.
- a & b is the stochastic multiply, and s ? b : a is the scaled add.

The UART/FSM host interface from the report is still a separate, later step.

### Cost

Small in hardware: 3 RAMB36 (one LUT each) out of 135, and a few DSP48s for
the expected-value math. Most of the work was the controls, because 16
switches can't hold two 11-bit codes.

### Files changed

| File | Change |
|---|---|
| `sv_code/nexys4ddr_top.sv` | Reworked: three `sng` instances, AND/MUX, five ones counters, expected-value math, display select |
| `constraints/nexys4ddr.xdc` | Added `BTNL` (P17) and `BTNR` (M17); removed `LED16_R`; added the new buttons to the false-path list |
| `sv_code/tb_nexys4ddr_top.sv` | New self-checking testbench for the top level (simulation fileset only) |
| `sv_code/seven_seg.sv` | Unchanged |

### Board mapping (replaces the one above)

| Board | Function |
|---|---|
| `SW[10:0]` | code for A/B loads |
| `BTNL` / `BTNR` / `BTNC` | load A / load B / load both, from `SW[10:0]` |
| `CPU_RESETN` | reset. On release, A and B load `SW[10:0]` and S loads `S_CODE`. Same at power-on. |
| `SW[13:11]` | display select: 0 = a, 1 = b, 2 = s, 3 = a & b, 4 = mux (5–7 show zeros) |
| `SW[14]` | speed: 0 = 4 Hz tick, 1 = every clock |
| `SW[15]` | run |
| `LED[4:0]` | live bits a, b, s, a & b, mux |
| 7-seg left | **expected** 1s per 65,535 bits for the selected stream (hex) |
| 7-seg right | **measured** 1s (last full window in fast mode, running count in slow mode) |

### Design decisions

- **S_CODE = 1363.** It's the `lut_s.mem` entry closest to 0.5 (T = 0x7FAA),
  matching the report ("the entry of its own LUT closest to 0.5").
- **Separate seeds:** A = `ACE1`, B = `1D2C`, S = `5EED`. Each SNG also keeps
  its own taps and shuffle map from the `sng.sv` header.
- **Power-on reset with no extra logic.** The reset synchronizer starts at 0
  when the FPGA is configured, so `rst` is high for two cycles at startup.
  The first cycle after reset ends (`rst_release`) loads all three SNGs, so
  they always start with a threshold and their own seed.
- **Expected values in hardware:**
  - a, b, s: T.
  - a & b: `(T_A * T_B) >> 16`.
  - mux: `((65535 - T_S) * T_A + T_S * T_B) >> 16`.
  - Dividing by 2^16 instead of 65,535 is off by at most a couple of counts.
  - Registered, so the multiplies are off the critical path. Thresholds only
    change on a load.
- **Counters:** the earlier ones counter generalized to five streams with one
  shared bit counter. Any load clears them all.
- **Why a, b, s match exactly but a & b and mux don't:**
  - A 65,535-bit window is one full period of each LFSR, so each SNG's count
    is exactly T.
  - The products and MUX depend on how the three different LFSR sequences
    line up, so they show real stochastic error. That error is what the
    project is measuring.

### Verification (Verilator)

`tb_nexys4ddr_top.sv` drives the buttons and switches and reads the results
back by decoding `SEG`/`AN`. It doesn't use internal signals for the display
checks. It also checks every cycle that `LED[3] = a & b` and
`LED[4] = s ? b : a`.

Power-on: T_A = 0C16, T_B = 0DEE (code 1000), T_S = 7FAA.

| A code / B code | Stream | Expected | Measured | Error |
|---|---|---|---|---|
| 1500 / 1342 (BTNL, BTNR) | a | E850 | E850 | 0 |
| | b | 8FE7 | 8FE7 | 0 |
| | s | 7FAA | 7FAA | 0 |
| | a & b | 8296 | 82C4 | +46 (0.070%) |
| | mux | BC38 | BBEE | −74 (0.113%) |
| 1200 / 1200 (BTNC) | a | 3490 | 3490 | 0 |
| | b | 3C97 | 3C97 | 0 |
| | s | 7FAA | 7FAA | 0 |
| | a & b | 0C70 | 0C87 | +23 (0.035%) |
| | mux | 3890 | 38B1 | +33 (0.050%) |

Result: PASS. Run from the repo root:

```
verilator --binary --timing -Wno-fatal -Wno-lint --top-module tb_nexys4ddr_top \
  sv_code/tb_nexys4ddr_top.sv sv_code/nexys4ddr_top.sv sv_code/seven_seg.sv \
  sv_code/sng.sv sv_code/sng_lut.sv sv_code/lfsr_shuffle.sv sv_code/sng_comparator.sv
./obj_dir/Vtb_nexys4ddr_top
```

### Board test procedure (replaces the one above)

1. Press CPU_RESET.
2. Set a code on `SW[10:0]` and press BTNL. Set another code and press BTNR.
3. Turn `SW[15]` and `SW[14]` up.
4. Step `SW[13:11]` through 0–4:
   - 0/1/2 (a, b, s): the two display halves match exactly.
   - 3/4 (a & b, mux): the halves are close, with an error of a fraction of
     a percent.
5. Turn `SW[14]` down for slow mode. `LED[3]` lights only when `LED[0]` and
   `LED[1]` are both on. `LED[4]` follows `LED[1]` when `LED[2]` is on and
   `LED[0]` when it's off.

### Open items (in addition to the ones above)

- [ ] Add `Python_Code/lut_b.mem` and `lut_s.mem` to the Vivado design sources
  (not only `lut_a.mem`), and `tb_nexys4ddr_top.sv` to the simulation sources.
- [ ] After synthesis, utilization should show 3 RAMB36, with no
  `Synth 8-4445` warnings.

## 2026-12-01: UART experiment top, host sweeps, and metrics

Written with Claude Code (Opus 5.5).

### Goal

Collect the two metrics from the proposal on hardware: encoding accuracy of
the voltage-to-probability mapping, and arithmetic error against bitstream
length. Ivan's controller (`sng_experiment.sv`) only had byte ports, so it
needed a UART, a board top, and a host script.

### Files added

| File | Purpose |
|---|---|
| `sv_code/uart.sv` | 115200 8N1 UART, serial logic from `sng_image_demo/demo_uart.sv`, valid/ready handshake to match the controller |
| `sv_code/experiment_top.sv` | Board top: reset synchronizer, UART, `sng_experiment`; seven-segment anodes held off |
| `constraints/experiment.xdc` | Clock, reset, UART (C4 in, D4 out), anodes |
| `experiment/build.tcl` | Builds a fresh Vivado project in `experiment/build/` and copies `bitstream/experiment_top.bit` |
| `experiment/sng_host.py` | Serial protocol and a bit-exact Python model of `sng_experiment` |
| `experiment/sweep.py` | `selftest`, `check`, `encoding`, and `arithmetic` commands; one CSV row per run |
| `experiment/plot.py` | Metrics CSVs, tables, and the report figures |

Also fixed: `constraints/nexys4ddr.xdc` had unresolved merge-conflict markers
from merge `51782bf`.

### Design decisions

- **Separate top and build script.** The switch demo's Vivado project stays
  untouched; the experiment builds from a script with its own XDC.
- **Bit-exact model.** Each LFSR's full period is precomputed, and a seed just
  picks the starting point. The model reproduces all reference counts in
  `tb_sng_experiment.sv`. The host checks every board reply against it.
- **Encoding sweep.** All 2048 codes on all three SNGs at L = 2^4..2^15 and
  65535, fresh random seeds per run (26,624 runs). Error is measured against
  the switching model, over codes with 0.01 <= P <= 0.99.
- **Arithmetic sweep.** 256 random operand pairs, codes from each device's own
  LUT, S at code 1363, same pairs at every L (3,328 runs). Error is measured
  against p_a p_b and (p_a + p_b)/2 with p = T/65535.
- **Ideal reference.** sqrt(p(1-p)/L), the error of a truly random bitstream.

### Verification

- Verilator lint clean on the new files.
- Host serial path tested against a fake FPGA on a pseudo-terminal.
- Board: all 29,952 sweep runs matched the model bit for bit.

### Results

| L | Encoding RMS (SNG A) | Multiply RMS | Scaled add RMS |
|---|---|---|---|
| 16 | 0.104 | 0.109 | 0.133 |
| 256 | 0.0288 | 0.0290 | 0.0340 |
| 4096 | 0.00704 | 0.00716 | 0.00787 |
| 32768 | 0.00177 | 0.00209 | 0.00251 |
| 65535 | 4.4e-6 | 6.7e-4 | 1.2e-3 |

- Errors fall as 1/sqrt(L). At the full period the encoding error is only LUT
  rounding.
- Errors are 1.2-1.5x the ideal for L <= 4096. Feeding the model the same LFSR
  values in random order brings this to 1.00x, so the excess is correlation
  between consecutive LFSR states.

### Problems encountered

- Ren's image runs took ~16 ms per request, far above the 2.2 ms serial
  transfer, most likely the USB-UART bridge's 16 ms latency timer.
