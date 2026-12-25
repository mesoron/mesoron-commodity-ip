// Copyright 2027 Mesoron
// SPDX-License-Identifier: Apache-2.0
// io_spi: OpenTitan's SPI host (third_party/opentitan, commit 96f90ea5, unchanged) behind our APB bridge.
// One chip select; standard, dual and quad modes (sd[3:0]); no pass-through.
// Register map: OpenTitan's (spi_host_reg_pkg), byte addresses 0x00-0x34 (RXDATA 0x24 and TXDATA 0x28 are windows).
// Alerts as io_uart.
module io_spi (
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
  output logic        sck,
  output logic        sck_en,
  output logic        csb,
  output logic        csb_en,
  output logic [3:0]  sd_o,
  output logic [3:0]  sd_en,
  input  logic [3:0]  sd_i,
  output logic [1:0]  irq,
  output logic        err
);
  tlul_pkg::tl_h2d_t tl_h2d;
  tlul_pkg::tl_d2h_t tl_d2h;
  logic bridge_err;
  apb2tlul #(.AW(6)) u_bridge (.clk, .rst_n, .psel, .penable, .pwrite, .paddr, .pwdata, .prdata, .pready, .pslverr,
                                  .intg_err(bridge_err), .tl_o(tl_h2d), .tl_i(tl_d2h));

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
  spi_device_pkg::passthrough_rsp_t pt_rsp;
  logic lsio_trigger;

  spi_host #(.AlertAsyncOn(1'b0), .NumCS(1), .EnableRacl(1'b0)) u_spi (
    .clk_i(clk), .rst_ni(rst_n), .tl_i(tl_h2d), .tl_o(tl_d2h),
    .alert_rx_i(alert_rx), .alert_tx_o(alert_tx),
    .racl_policies_i(racl_policies), .racl_error_o(racl_error),
    .cio_sck_o(sck), .cio_sck_en_o(sck_en), .cio_csb_o(csb), .cio_csb_en_o(csb_en),
    .cio_sd_o(sd_o), .cio_sd_en_o(sd_en), .cio_sd_i(sd_i),
    .passthrough_i(spi_device_pkg::PASSTHROUGH_REQ_DEFAULT), .passthrough_o(pt_rsp),
    .lsio_trigger_o(lsio_trigger), .intr_error_o(irq[0]), .intr_spi_event_o(irq[1])
  );

  assign err = alert_tx[0].alert_p | ~alert_tx[0].alert_n | bridge_err;
endmodule
