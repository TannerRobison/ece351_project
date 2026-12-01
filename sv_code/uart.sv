// uart.sv
//
// 8N1 UART for the experiment link to the host PC. The serial logic is the
// same as sng_image_demo/demo_uart.sv; the byte ports use the handshake
// sng_controller expects.
//
// RX: rx_valid pulses for one clock with rx_data once a byte's stop bit is
//     seen. Each bit is sampled in its middle. A start bit that is gone by
//     its middle is treated as a glitch, and a byte whose stop bit is low is
//     dropped.
// TX: a byte is accepted on a clock edge with tx_valid && tx_ready.
//     tx_ready stays low until that byte's stop bit has been sent.
//
// CLKS_PER_BIT = clock / baud. The default 868 is 100 MHz / 115,200 rounded,
// which runs 0.006% fast.

module uart #(
    parameter int CLKS_PER_BIT = 868
) (
    input  logic       clk,
    input  logic       rst,       // synchronous, active high
    input  logic       rx,        // serial in, idles high
    output logic       tx,        // serial out, idles high
    output logic       rx_valid,  // one pulse per received byte
    output logic [7:0] rx_data,
    input  logic       tx_valid,
    input  logic [7:0] tx_data,
    output logic       tx_ready   // byte accepted on edge with valid && ready
);

    localparam int TIMER_W = $clog2(CLKS_PER_BIT);
    localparam logic [TIMER_W-1:0] BIT_LAST  = TIMER_W'(CLKS_PER_BIT - 1);
    localparam logic [TIMER_W-1:0] HALF_LAST = TIMER_W'(CLKS_PER_BIT / 2 - 1);

    // ---- Receiver ----
    //
    // rx is asynchronous, so it goes through two flip-flops first. After a
    // falling edge, wait half a bit to land in the middle of the start bit,
    // then sample once per bit.
    typedef enum logic [1:0] {RX_IDLE, RX_START, RX_DATA, RX_STOP} rx_state_t;

    (* ASYNC_REG = "TRUE" *) logic [1:0] rx_sync;
    rx_state_t          rx_state;
    logic [TIMER_W-1:0] rx_timer;
    logic [2:0]         rx_index;
    logic [7:0]         rx_shift;

    always_ff @(posedge clk) begin
        if (rst) begin
            rx_sync  <= 2'b11;
            rx_state <= RX_IDLE;
            rx_timer <= '0;
            rx_index <= '0;
            rx_shift <= '0;
            rx_data  <= '0;
            rx_valid <= 1'b0;
        end else begin
            rx_sync  <= {rx_sync[0], rx};
            rx_valid <= 1'b0;
            if (rx_state == RX_IDLE) begin
                if (!rx_sync[1]) begin
                    rx_timer <= HALF_LAST;
                    rx_state <= RX_START;
                end
            end else if (rx_timer != 0) begin
                rx_timer <= rx_timer - 1'b1;
            end else begin
                rx_timer <= BIT_LAST;
                case (rx_state)
                    RX_START: begin
                        rx_index <= '0;
                        rx_state <= rx_sync[1] ? RX_IDLE : RX_DATA;
                    end
                    RX_DATA: begin
                        // LSB first, so shift in from the top.
                        rx_shift <= {rx_sync[1], rx_shift[7:1]};
                        rx_index <= rx_index + 1'b1;
                        if (rx_index == 3'd7)
                            rx_state <= RX_STOP;
                    end
                    RX_STOP: begin
                        if (rx_sync[1]) begin
                            rx_data  <= rx_shift;
                            rx_valid <= 1'b1;
                        end
                        rx_state <= RX_IDLE;
                    end
                    default: rx_state <= RX_IDLE;
                endcase
            end
        end
    end

    // ---- Transmitter ----
    //
    // tx_shift holds {stop, data, start} and is sent LSB first. tx_left
    // counts the bits still to go, so 0 means idle and ready.
    logic [9:0]         tx_shift;
    logic [3:0]         tx_left;
    logic [TIMER_W-1:0] tx_timer;

    assign tx_ready = (tx_left == 0);
    assign tx       = tx_shift[0];

    always_ff @(posedge clk) begin
        if (rst) begin
            tx_shift <= '1;
            tx_left  <= '0;
            tx_timer <= '0;
        end else if (tx_ready) begin
            if (tx_valid) begin
                tx_shift <= {1'b1, tx_data, 1'b0};
                tx_left  <= 4'd10;
                tx_timer <= BIT_LAST;
            end
        end else if (tx_timer == 0) begin
            tx_shift <= {1'b1, tx_shift[9:1]};
            tx_left  <= tx_left - 1'b1;
            tx_timer <= BIT_LAST;
        end else begin
            tx_timer <= tx_timer - 1'b1;
        end
    end

endmodule
