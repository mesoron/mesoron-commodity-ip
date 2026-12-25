// Copyright 2026 Mesoron
// SPDX-License-Identifier: Apache-2.0
// apb2tlul: APB (requester side: ours) to TileLink-UL (OpenTitan's register interface), one access at a time.
// 32-bit data, full-word accesses only (a_size 2, all byte lanes).
// The request leaves in the APB setup cycle; the APB access ends (pready) once the response has arrived.
// The command and write-data integrity codes are added by OpenTitan's tlul_cmd_intg_gen; the response's integrity code is
// checked by tlul_rsp_intg_chk (both unchanged, third_party/opentitan). A wrong response code ends the access with
// pslverr and raises `intg_err` for that cycle.
module apb2tlul #(
  parameter int AW = 6
) (
  input  logic          clk,
  input  logic          rst_n,
  input  logic          psel,
  input  logic          penable,
  input  logic          pwrite,
  input  logic [AW-1:0] paddr,
  input  logic [31:0]   pwdata,
  output logic [31:0]   prdata,
  output logic          pready,
  output logic          pslverr,
  output logic          intg_err,
  output tlul_pkg::tl_h2d_t tl_o,
  input  tlul_pkg::tl_d2h_t tl_i
);
  // busy: request accepted, response awaited; done: response held until the APB access phase ends
  logic busy, done, err_q;
  logic [31:0] rdata_q;
  logic rsp_err;

  tlul_pkg::tl_h2d_t req;
  always_comb begin
    req = tlul_pkg::TL_H2D_DEFAULT;
    req.a_valid   = psel & ~busy & ~done;
    req.a_opcode  = pwrite ? tlul_pkg::PutFullData : tlul_pkg::Get;
    req.a_size    = 2'd2;
    req.a_source  = '0;
    req.a_address = 32'(paddr);
    req.a_mask    = 4'hF;
    req.a_data    = pwrite ? pwdata : 32'h0;
    req.d_ready   = 1'b1;
  end

  tlul_cmd_intg_gen u_cmd_gen (.tl_i(req), .tl_o(tl_o));
  tlul_rsp_intg_chk u_rsp_chk (.tl_i(tl_i), .err_o(rsp_err));

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      busy <= 1'b0; done <= 1'b0; err_q <= 1'b0; rdata_q <= 32'h0;
    end else begin
      if (req.a_valid && tl_i.a_ready) busy <= 1'b1;
      if (busy && tl_i.d_valid) begin
        busy <= 1'b0; done <= 1'b1; rdata_q <= tl_i.d_data; err_q <= tl_i.d_error | rsp_err;
      end
      if (pready) done <= 1'b0;
    end
  end

  assign pready   = psel & penable & done;
  assign prdata   = pready ? rdata_q : 32'h0;
  assign pslverr  = pready & err_q;
  assign intg_err = rsp_err;
endmodule
