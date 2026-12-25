// Copyright 2027 Mesoron
// SPDX-License-Identifier: Apache-2.0
// io_i2c: OpenTitan's I2C (controller and target; third_party/opentitan, commit 96f90ea5, unchanged) behind our APB
// bridge. Register map: OpenTitan's (i2c_reg_pkg), byte addresses 0x00-0x7C.
// Open-drain lines: the I2C drives a line low by `*_en` (its `*_o` is 0). The wrapper gives the I2C the line as the bus
// sees it, `scl_i & ~scl_en` (and the same for SDA): in silicon the pad input already includes our own pull-down, so this
// changes nothing; in a test it lets the stimulus give only the other devices' level, and lets the controller address the
// block's own target. Alerts as io_uart.
module io_i2c (
  input  logic        clk,
  input  logic        rst_n,
  input  logic        psel,
  input  logic        penable,
  input  logic        pwrite,
  input  logic [6:0]  paddr,
  input  logic [31:0] pwdata,
  output logic [31:0] prdata,
  output logic        pready,
  output logic        pslverr,
  input  logic        scl_i,
  input  logic        sda_i,
  output logic        scl_en,
  output logic        sda_en,
  output logic [14:0] irq,
  output logic        err
);
  tlul_pkg::tl_h2d_t tl_h2d;
  tlul_pkg::tl_d2h_t tl_d2h;
  logic bridge_err;
  apb2tlul #(.AW(7)) u_bridge (.clk, .rst_n, .psel, .penable, .pwrite, .paddr, .pwdata, .prdata, .pready, .pslverr,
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
  prim_ram_1p_pkg::ram_1p_cfg_req_t ram_cfg_req;
  prim_ram_1p_pkg::ram_1p_cfg_rsp_t ram_cfg_rsp;
  assign ram_cfg_req = '0;   // the generic RAM model takes no configuration
  logic scl_o, sda_o, lsio_trigger;

  i2c #(.AlertAsyncOn(1'b0), .EnableRacl(1'b0)) u_i2c (
    .clk_i(clk), .rst_ni(rst_n),
    .ram_cfg_i(ram_cfg_req), .ram_cfg_o(ram_cfg_rsp),
    .tl_i(tl_h2d), .tl_o(tl_d2h),
    .alert_rx_i(alert_rx), .alert_tx_o(alert_tx),
    .racl_policies_i(racl_policies), .racl_error_o(racl_error),
    .cio_scl_i(scl_i & ~scl_en), .cio_scl_o(scl_o), .cio_scl_en_o(scl_en),
    .cio_sda_i(sda_i & ~sda_en), .cio_sda_o(sda_o), .cio_sda_en_o(sda_en),
    .lsio_trigger_o(lsio_trigger),
    .intr_fmt_threshold_o(irq[0]), .intr_rx_threshold_o(irq[1]), .intr_acq_threshold_o(irq[2]),
    .intr_rx_overflow_o(irq[3]), .intr_controller_halt_o(irq[4]), .intr_scl_interference_o(irq[5]),
    .intr_sda_interference_o(irq[6]), .intr_stretch_timeout_o(irq[7]), .intr_sda_unstable_o(irq[8]),
    .intr_cmd_complete_o(irq[9]), .intr_tx_stretch_o(irq[10]), .intr_tx_threshold_o(irq[11]),
    .intr_acq_stretch_o(irq[12]), .intr_unexp_stop_o(irq[13]), .intr_host_timeout_o(irq[14])
  );

  assign err = alert_tx[0].alert_p | ~alert_tx[0].alert_n | bridge_err;
endmodule
