// Copyright 2026 Mesoron
// SPDX-License-Identifier: Apache-2.0
// io_uart: OpenTitan's UART (third_party/opentitan, commit 96f90ea5, unchanged) behind our APB bridge.
// Register map: OpenTitan's (uart_reg_pkg), byte addresses 0x00-0x30. Alerts are synchronous; the wrapper acknowledges
// them (four-phase handshake of prim_alert_sender) and reports any alert, a malformed alert pair or a wrong response
// integrity code on `err`.
module io_uart (
  input  logic        clk,
  input  logic        rst_n,
  input  logic        psel,
  input  logic        penable,
  input  logic        pwrite,
  input  logic [5:0]  paddr,
  input  logic [31:0] pwdata,
  output logic [31:0] prdata,
  output logic        pready,
  output logic        pslverr,
  input  logic        rx,
  output logic        tx,
  output logic        tx_en,
  output logic [8:0]  irq,
  output logic        err
);
  tlul_pkg::tl_h2d_t tl_h2d;
  tlul_pkg::tl_d2h_t tl_d2h;
  logic bridge_err;

  apb2tlul #(.AW(6)) u_bridge (
    .clk, .rst_n, .psel, .penable, .pwrite, .paddr, .pwdata, .prdata, .pready, .pslverr,
    .intg_err(bridge_err), .tl_o(tl_h2d), .tl_i(tl_d2h)
  );

  prim_alert_pkg::alert_tx_t [0:0] alert_tx;
  prim_alert_pkg::alert_rx_t [0:0] alert_rx;
  logic ack_q;
  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) ack_q <= 1'b0;
    else        ack_q <= alert_tx[0].alert_p;
  end
  always_comb begin
    alert_rx[0] = prim_alert_pkg::ALERT_RX_DEFAULT;
    alert_rx[0].ack_p = ack_q;
    alert_rx[0].ack_n = ~ack_q;
  end

  top_racl_pkg::racl_policy_vec_t racl_policies;
  assign racl_policies = '0;
  top_racl_pkg::racl_error_log_t racl_error;
  logic lsio_trigger;

  uart #(
    .AlertAsyncOn(1'b0),
    .EnableRacl(1'b0)
  ) u_uart (
    .clk_i(clk), .rst_ni(rst_n),
    .tl_i(tl_h2d), .tl_o(tl_d2h),
    .alert_rx_i(alert_rx), .alert_tx_o(alert_tx),
    .racl_policies_i(racl_policies), .racl_error_o(racl_error),
    .lsio_trigger_o(lsio_trigger),
    .cio_rx_i(rx), .cio_tx_o(tx), .cio_tx_en_o(tx_en),
    .intr_tx_watermark_o(irq[0]), .intr_rx_watermark_o(irq[1]), .intr_tx_done_o(irq[2]),
    .intr_rx_overflow_o(irq[3]), .intr_rx_frame_err_o(irq[4]), .intr_rx_break_err_o(irq[5]),
    .intr_rx_timeout_o(irq[6]), .intr_rx_parity_err_o(irq[7]), .intr_tx_empty_o(irq[8])
  );

  assign err = alert_tx[0].alert_p | ~alert_tx[0].alert_n | bridge_err;
endmodule
