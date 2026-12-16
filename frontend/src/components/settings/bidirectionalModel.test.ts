import { describe, expect, it } from "vitest";
import {
  describeAidgeCredentials,
  describeProviderTest,
} from "./bidirectionalModel";

describe("bidirectionalModel", () => {
  it("reports exactly which Alibaba credentials are still missing", () => {
    expect(
      describeAidgeCredentials(
        {
          access_key_id_configured: true,
          access_key_secret_configured: false,
          access_key_id_mask: "LTAI****7654",
          access_key_secret_mask: "",
          ready: false,
          missing_fields: ["access_key_secret"],
        },
        true,
      ),
    ).toEqual({
      idConfigured: true,
      secretConfigured: false,
      ready: false,
      idMask: "LTAI****7654",
      missingLabels: ["AccessKey Secret"],
    });
  });

  it("handles complete and legacy credential states", () => {
    const complete = describeAidgeCredentials(
      {
        access_key_id_configured: true,
        access_key_secret_configured: true,
        access_key_id_mask: "LTAI****7654",
        access_key_secret_mask: "********",
        ready: true,
        missing_fields: [],
      },
      false,
    );
    expect(complete.ready).toBe(true);
    expect(complete.missingLabels).toEqual([]);
    expect(describeAidgeCredentials(null, false).ready).toBe(true);
  });

  it("presents handshake success and localized Aidge failures", () => {
    const success = describeProviderTest({
      ok: true,
      provider: "aidge_bidirectional",
      routed_endpoint: "Aidge 实时语音同传（会话握手成功）",
      latency_ms: 84.2,
      error_code: null,
      message: "连接成功，鉴权与实时会话握手已通过",
      hint: "测试未发送音频。",
    });
    expect(success).toMatchObject({
      tone: "success",
      title: "连接成功，鉴权与实时会话握手已通过",
      detail: "Aidge 实时语音同传（会话握手成功） · 84.2 ms",
      hint: "测试未发送音频。",
    });

    const timeout = describeProviderTest({
      ok: false,
      provider: "aidge_bidirectional",
      routed_endpoint: "",
      latency_ms: null,
      error_code: "aidge_handshake_timeout",
    });
    expect(timeout).toMatchObject({
      tone: "error",
      title: "连接握手超时",
      detail: "错误码：aidge_handshake_timeout",
    });
    expect(timeout?.hint).toContain("网络");
  });
});
