import { describe, expect, it } from "vitest";
import {
  b64urlDecode,
  b64urlEncode,
  credentialJSON,
  creationOptions,
  requestOptions,
} from "./webauthn";

const bytes = (...v: number[]) => new Uint8Array(v);

describe("base64url", () => {
  it("round-trips without padding or +/ characters", () => {
    const data = bytes(251, 255, 191, 0, 1);
    const text = b64urlEncode(data);
    expect(text).toBe("-_-_AAE");
    expect(Array.from(b64urlDecode(text))).toEqual(Array.from(data));
  });
});

describe("options", () => {
  it("decodes the challenge, user id and excluded credentials", () => {
    const o = creationOptions({
      challenge: "AQID",
      rp: { id: "localhost", name: "SimAI" },
      user: { id: "BAU", name: "o@example.com", displayName: "o@example.com" },
      pubKeyCredParams: [{ type: "public-key", alg: -7 }],
      excludeCredentials: [{ id: "Bwg", type: "public-key" }],
    });
    expect(Array.from(o.challenge as Uint8Array)).toEqual([1, 2, 3]);
    expect(Array.from(o.user.id as Uint8Array)).toEqual([4, 5]);
    expect(Array.from(o.excludeCredentials?.[0]?.id as Uint8Array)).toEqual([7, 8]);
  });

  it("leaves allowCredentials out for a discoverable sign-in", () => {
    const o = requestOptions({
      challenge: "AQID",
      rpId: "localhost",
      userVerification: "required",
    });
    expect("allowCredentials" in o).toBe(false);
    const scoped = requestOptions({
      challenge: "AQID",
      allowCredentials: [{ id: "Bwg", type: "public-key" }],
    });
    expect(scoped.allowCredentials).toHaveLength(1);
  });
});

describe("credentialJSON", () => {
  it("encodes an assertion for the server", () => {
    const json = credentialJSON({
      id: "Bwg",
      rawId: bytes(7, 8).buffer,
      type: "public-key",
      response: {
        clientDataJSON: bytes(1).buffer,
        authenticatorData: bytes(2).buffer,
        signature: bytes(3).buffer,
        userHandle: bytes(4).buffer,
      },
    });
    expect(json).toEqual({
      id: "Bwg",
      rawId: "Bwg",
      type: "public-key",
      response: {
        clientDataJSON: "AQ",
        authenticatorData: "Ag",
        signature: "Aw",
        userHandle: "BA",
      },
      clientExtensionResults: {},
    });
  });

  it("encodes a registration with transports", () => {
    const json = credentialJSON({
      id: "Bwg",
      rawId: bytes(7, 8).buffer,
      type: "public-key",
      response: {
        clientDataJSON: bytes(1).buffer,
        attestationObject: bytes(9).buffer,
        getTransports: () => ["internal"],
      },
    });
    expect(json.response).toEqual({
      clientDataJSON: "AQ",
      attestationObject: "CQ",
      transports: ["internal"],
    });
  });
});
