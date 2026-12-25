import { describe, expect, it } from "vitest";
import { parseCookieInput } from "./cookieParser";

describe("parseCookieInput (Paste as cURL & Cookie header parser)", () => {
  it("parses Chrome/Brave bash Copy as cURL with -H 'cookie: ...' and multiline backslash continuations", () => {
    const input = `curl 'https://x.com/i/api/graphql/HomeTimeline' \\
      -H 'accept: */*' \\
      -H 'cookie: guest_id=v1%3A123; auth_token=tok_bash_1; ct0=ct0_bash_1; twid=u%3D42' \\
      -H 'user-agent: Mozilla/5.0'`;

    const res = parseCookieInput(input);
    expect(res.valid).toBe(true);
    expect(res.detectedFormat).toBe("curl_bash");
    expect(res.authToken).toBe("tok_bash_1");
    expect(res.ct0).toBe("ct0_bash_1");
    expect(res.cookieString).toContain("guest_id=v1%3A123");
    expect(res.cookieCount).toBe(4);
    expect(res.summary).toContain("Detected cURL command");
  });

  it("parses Chrome/Brave bash cURL with -b '...' and ANSI-C $'...' quoting", () => {
    const input = String.raw`curl 'https://x.com/i/api/graphql/HomeTimeline' \
      -b $'guest_id=v1%3A999; note=\'hello\'; auth_token="tok_ansic"; ct0=ct0_ansic'`;

    const res = parseCookieInput(input);
    expect(res.valid).toBe(true);
    expect(res.detectedFormat).toBe("curl_bash");
    expect(res.authToken).toBe("tok_ansic");
    expect(res.ct0).toBe("ct0_ansic");
  });

  it("parses Windows cmd Copy as cURL with ^\" quoting and ^ line continuations", () => {
    const input =
      'curl ^"https://x.com/i/api/graphql/HomeTimeline^" ^\r\n' +
      '  -H ^"accept: */*^" ^\r\n' +
      '  -H ^"cookie: guest_id=v1^%3A777; auth_token=tok_win; ct0=ct0_win^" ^\r\n' +
      '  -H ^"user-agent: Edge^"';

    const res = parseCookieInput(input);
    expect(res.valid).toBe(true);
    expect(res.detectedFormat).toBe("curl_cmd");
    expect(res.authToken).toBe("tok_win");
    expect(res.ct0).toBe("ct0_win");
    expect(res.cookieString).toContain("guest_id=v1%3A777");
  });

  it("falls back to x-csrf-token header when ct0 is omitted from cookies", () => {
    const input = `curl 'https://x.com/i/api/graphql/HomeTimeline' \\
      -b 'guest_id=v1%3A123; auth_token=tok_no_ct0' \\
      -H 'x-csrf-token: ct0_from_csrf_hdr'`;

    const res = parseCookieInput(input);
    expect(res.valid).toBe(true);
    expect(res.authToken).toBe("tok_no_ct0");
    expect(res.ct0).toBe("ct0_from_csrf_hdr");
    expect(res.ct0FromCsrfHeader).toBe(true);
    expect(res.cookieString).toContain("ct0=ct0_from_csrf_hdr");
    expect(res.summary).toContain("x-csrf-token");
  });

  it("parses raw Cookie header, plain cookie string, and multiline HTTP headers", () => {
    const hdr = parseCookieInput('Cookie: auth_token="tok_hdr"; ct0=ct0_hdr');
    expect(hdr.valid).toBe(true);
    expect(hdr.detectedFormat).toBe("cookie_header");
    expect(hdr.authToken).toBe("tok_hdr");
    expect(hdr.ct0).toBe("ct0_hdr");

    const plain = parseCookieInput("auth_token=tok_plain; ct0=ct0_plain; lang=en");
    expect(plain.valid).toBe(true);
    expect(plain.detectedFormat).toBe("cookie_string");
    expect(plain.cookieCount).toBe(3);

    const ml = parseCookieInput("accept: */*\ncookie: auth_token=tok_ml\nx-csrf-token: ct0_ml");
    expect(ml.valid).toBe(true);
    expect(ml.detectedFormat).toBe("http_headers");
    expect(ml.ct0).toBe("ct0_ml");
  });

  it("reports helpful error hints for empty, unrecognized, or incomplete inputs", () => {
    expect(parseCookieInput("").detectedFormat).toBe("empty");
    expect(parseCookieInput("   ").valid).toBe(false);

    const bad = parseCookieInput("hello world");
    expect(bad.valid).toBe(false);
    expect(bad.detectedFormat).toBe("unknown");
    expect(bad.hint).toContain("Copy as cURL");

    const missingAuth = parseCookieInput("curl 'https://x.com' -b 'ct0=only_ct0'");
    expect(missingAuth.valid).toBe(false);
    expect(missingAuth.missing).toEqual(["auth_token"]);
    expect(missingAuth.hint).toContain("auth_token");

    const missingCt0 = parseCookieInput("curl 'https://x.com' -b 'auth_token=only_auth'");
    expect(missingCt0.valid).toBe(false);
    expect(missingCt0.missing).toEqual(["ct0"]);
    expect(missingCt0.hint).toContain("ct0");
  });
});
