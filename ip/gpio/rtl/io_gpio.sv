// Copyright 2027 Mesoron
// SPDX-License-Identifier: Apache-2.0
// io_gpio: OpenTitan's GPIO (the Earl Grey top's generated version, third_party/opentitan, commit 96f90ea5, unchanged)
// behind our APB bridge. 32 pins, inputs synchronized (GpioAsyncOn), no
// hardware straps. Register map: OpenTitan's (gpio_reg_pkg), byte addresses 0x000-0x2FC. Alerts as io_uart.
module io_gpio (
  input  logic        clk,
  input  logic        rst_n,
  input  logic        psel,
  input  logic        penable,
  input  logic        pwrite,
  input  logic [9:0]  paddr,
  input  logic [31:0] pwdata,
  output logic [31:0] prdata,
  output logic        pready,
  output logic        pslverr,
  input  logic [31:0] gpio_i,
  output logic [31:0] gpio_o,
  output logic [31:0] gpio_en,
  output logic [31:0] irq,
  output logic        err
);
  tlul_pkg::tl_h2d_t tl_h2d;
  tlul_pkg::tl_d2h_t tl_d2h;
  logic bridge_err;
  apb2tlul #(.AW(10)) u_bridge (.clk, .rst_n, .psel, .penable, .pwrite, .paddr, .pwdata, .prdata, .pready, .pslverr,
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
  gpio_pkg::gpio_straps_t straps;

  gpio #(.AlertAsyncOn(1'b0), .GpioAsHwStrapsEn(1'b0), .GpioAsyncOn(1'b1), .EnableRacl(1'b0), .RaclErrorRsp(1'b0)) u_gpio (
    .clk_i(clk), .rst_ni(rst_n), .strap_en_i(1'b0), .sampled_straps_o(straps),
    .tl_i(tl_h2d), .tl_o(tl_d2h), .intr_gpio_o(irq),
    .alert_rx_i(alert_rx), .alert_tx_o(alert_tx),
    .racl_policies_i(racl_policies), .racl_error_o(racl_error),
    .cio_gpio_i(gpio_i), .cio_gpio_o(gpio_o), .cio_gpio_en_o(gpio_en)
  );

  assign err = alert_tx[0].alert_p | ~alert_tx[0].alert_n | bridge_err;
endmodule
