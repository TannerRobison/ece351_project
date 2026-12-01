// experiment_top.sv
//
// Board-level wrapper for the host-controlled experiments in the report, on
// the Digilent Nexys 4 DDR (xc7a100tcsg324-1). The PC sends a request over
// the board's USB-UART, sng_experiment loads the three SNGs and runs them
// with the AND multiplier and MUX adder for L cycles, and the five counts go
// back over the same link. experiment/sweep.py is the host side.
//
// This is a separate top from nexys4ddr_top (the switch/button demo), with
// its own pin file, constraints/experiment.xdc. experiment/build.tcl builds
// it.
//
// Link: 115,200 baud, 8N1. Byte protocol (sng_controller.md):
//   Request:  A5, then seven little-endian 16-bit words:
//             code A, code B, code S, seed A, seed B, seed S, L
//   Response: five little-endian 16-bit words:
//             count a, count b, count s, count a & b, count mux
//
// CPU_RESETN resets the controller and UART. A request cut off partway is
// dropped after 10 ms without a byte, so the host can just retry.
//
// LUT_FILE_* are bare file names. The build script adds
// Python_Code/lut_*.mem to the project so they resolve.

module experiment_top #(
    parameter string LUT_FILE_A   = "lut_a.mem",
    parameter string LUT_FILE_B   = "lut_b.mem",
    parameter string LUT_FILE_S   = "lut_s.mem",
    // 100 MHz / 115,200 baud.
    parameter int    CLKS_PER_BIT = 868
) (
    input  logic       CLK100MHZ,
    input  logic       CPU_RESETN,    // active low
    input  logic       UART_TXD_IN,   // PC -> FPGA
    output logic       UART_RXD_OUT,  // FPGA -> PC
    output logic [7:0] AN             // seven-segment anodes, active low
);

    logic clk;
    assign clk = CLK100MHZ;

    // ---- Reset synchronizer ----
    //
    // rstn_sync starts at 0 when the FPGA is configured, so rst is high for
    // the first two cycles. That is the power-on reset.
    (* ASYNC_REG = "TRUE" *) logic [1:0] rstn_sync = '0;
    logic rst;

    always_ff @(posedge clk)
        rstn_sync <= {rstn_sync[0], CPU_RESETN};

    assign rst = ~rstn_sync[1];

    // ---- UART ----
    //
    // The UART synchronizes UART_TXD_IN itself.
    logic       rx_valid, tx_valid, tx_ready;
    logic [7:0] rx_data, tx_data;

    uart #(
        .CLKS_PER_BIT(CLKS_PER_BIT)
    ) u_uart (
        .clk     (clk),
        .rst     (rst),
        .rx      (UART_TXD_IN),
        .tx      (UART_RXD_OUT),
        .rx_valid(rx_valid),
        .rx_data (rx_data),
        .tx_valid(tx_valid),
        .tx_data (tx_data),
        .tx_ready(tx_ready)
    );

    // ---- Controller, SNGs, and arithmetic ----
    sng_experiment #(
        .LUT_FILE_A(LUT_FILE_A),
        .LUT_FILE_B(LUT_FILE_B),
        .LUT_FILE_S(LUT_FILE_S)
    ) u_experiment (
        .clk     (clk),
        .rst     (rst),
        .rx_valid(rx_valid),
        .rx_data (rx_data),
        .tx_valid(tx_valid),
        .tx_data (tx_data),
        .tx_ready(tx_ready)
    );

    // ---- Display off ----
    //
    // Unused pins are pulled down by default, which would light every
    // digit. Hold the anodes high instead.
    assign AN = '1;

endmodule
