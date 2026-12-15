/**
 * Passkeys through the browser's own WebAuthn API (no library). The server sends the
 * options as JSON (base64url for binary fields) and verifies the JSON response.
 */

export function b64urlEncode(bytes: ArrayBuffer | Uint8Array): string {
  const view = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  let binary = "";
  for (const b of view) binary += String.fromCharCode(b);
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

export function b64urlDecode(text: string): Uint8Array<ArrayBuffer> {
  const base64 = text.replace(/-/g, "+").replace(/_/g, "/");
  const binary = atob(base64 + "=".repeat((4 - (base64.length % 4)) % 4));
  const out = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) out[i] = binary.charCodeAt(i);
  return out;
}

type Json = Record<string, unknown>;
interface Descriptor {
  id: string;
  type: string;
  transports?: string[];
}

const descriptors = (list: unknown): PublicKeyCredentialDescriptor[] | undefined =>
  Array.isArray(list)
    ? (list as Descriptor[]).map((d) => ({
        id: b64urlDecode(d.id),
        type: "public-key",
        ...(d.transports ? { transports: d.transports as AuthenticatorTransport[] } : {}),
      }))
    : undefined;

export function creationOptions(json: Json): PublicKeyCredentialCreationOptions {
  const user = json.user as { id: string; name: string; displayName: string };
  const options = {
    ...json,
    challenge: b64urlDecode(json.challenge as string),
    user: { ...user, id: b64urlDecode(user.id) },
  } as unknown as PublicKeyCredentialCreationOptions;
  const exclude = descriptors(json.excludeCredentials);
  if (exclude) options.excludeCredentials = exclude;
  return options;
}

export function requestOptions(json: Json): PublicKeyCredentialRequestOptions {
  const options = {
    ...json,
    challenge: b64urlDecode(json.challenge as string),
  } as unknown as PublicKeyCredentialRequestOptions;
  const allow = descriptors(json.allowCredentials);
  if (allow) options.allowCredentials = allow;
  else delete (options as { allowCredentials?: unknown }).allowCredentials;
  return options;
}

interface CredentialLike {
  id: string;
  rawId: ArrayBuffer;
  type: string;
  authenticatorAttachment?: string | null;
  response: {
    clientDataJSON: ArrayBuffer;
    attestationObject?: ArrayBuffer;
    authenticatorData?: ArrayBuffer;
    signature?: ArrayBuffer;
    userHandle?: ArrayBuffer | null;
    getTransports?: () => string[];
  };
}

/** The JSON form the server's webauthn library parses. */
export function credentialJSON(credential: CredentialLike): Json {
  const r = credential.response;
  const response: Json = { clientDataJSON: b64urlEncode(r.clientDataJSON) };
  if (r.attestationObject) {
    response.attestationObject = b64urlEncode(r.attestationObject);
    response.transports = r.getTransports?.() ?? [];
  }
  if (r.authenticatorData) response.authenticatorData = b64urlEncode(r.authenticatorData);
  if (r.signature) response.signature = b64urlEncode(r.signature);
  if (r.userHandle) response.userHandle = b64urlEncode(r.userHandle);
  return {
    id: credential.id,
    rawId: b64urlEncode(credential.rawId),
    type: credential.type,
    response,
    clientExtensionResults: {},
    ...(credential.authenticatorAttachment
      ? { authenticatorAttachment: credential.authenticatorAttachment }
      : {}),
  };
}

export function passkeysSupported(): boolean {
  return typeof window !== "undefined" && typeof window.PublicKeyCredential === "function";
}

export class PasskeyCancelled extends Error {}

async function run(promise: Promise<Credential | null>): Promise<Json> {
  try {
    const credential = await promise;
    if (!credential) throw new PasskeyCancelled("cancelled");
    return credentialJSON(credential as unknown as CredentialLike);
  } catch (e) {
    if (e instanceof DOMException && (e.name === "NotAllowedError" || e.name === "AbortError")) {
      throw new PasskeyCancelled(e.message);
    }
    throw e;
  }
}

export function createPasskey(options: Json): Promise<Json> {
  return run(navigator.credentials.create({ publicKey: creationOptions(options) }));
}

export function getPasskey(options: Json): Promise<Json> {
  return run(navigator.credentials.get({ publicKey: requestOptions(options) }));
}
