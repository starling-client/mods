const MAX_UPLOAD = 45 * 1024 * 1024;
const MAX_STORED = 25 * 1024 * 1024;
const MAX_IMAGE = 5 * 1024 * 1024;
const MAX_SHOTS = 6;
const MAX_PER_HOUR = 10;
const META = "mod-meta.json";
const MANIFEST = "sunrise-mod.toml";

const ID = /^[a-z0-9][a-z0-9_-]{1,39}$/;
const VERSION = /^\d+\.\d+\.\d+(-[0-9A-Za-z.-]+)?$/;
const PRIVATE_HOST =
  /^(localhost|127\.|0\.0\.0\.0|10\.|192\.168\.|169\.254\.|172\.(1[6-9]|2\d|3[01])\.|\[?::1\]?$|\[?f[cd])/i;

export default {
  async fetch(request, env, ctx) {
    const { pathname } = new URL(request.url);

    if (request.method === "GET" && (pathname === "/" || pathname === "/index.html")) {
      return html();
    }
    if (request.method === "POST" && pathname === "/submit") {
      return submit(request, env, ctx);
    }
    if (request.method === "POST" && pathname === "/repo") {
      return repo(request, env, ctx);
    }
    if (request.method === "POST" && pathname === "/images") {
      return images(request, env);
    }
    if (request.method === "GET" && pathname === "/queue") {
      return queue(env);
    }
    if (request.method === "GET" && pathname.startsWith("/file/")) {
      return file(pathname.slice(6), env);
    }
    return json({ ok: false, reasons: ["Not found."] }, 404);
  },
};

async function submit(request, env, ctx) {
  const ip = request.headers.get("CF-Connecting-IP") || "unknown";
  if (await overLimit(env, ip)) {
    return json({ ok: false, reasons: ["Too many uploads from this connection. Try again in an hour."] }, 429);
  }

  const query = new URL(request.url).searchParams;
  const fields = {
    source: text(query.get("source")),
    name: text(query.get("name")),
    author: text(query.get("author")),
    version: text(query.get("version")),
    license: text(query.get("license")),
    min_client: text(query.get("min_client")),
    description: text(query.get("description")),
  };

  const declared = Number(request.headers.get("content-length") || 0);
  if (declared > MAX_UPLOAD) {
    return json({ ok: false, reasons: ["The file is larger than 45 MB."] }, 413);
  }
  if (!request.body) {
    return json({ ok: false, reasons: ["No file was sent."] }, 400);
  }

  let bytes = null;
  let stream = request.body;
  if (declared > 0 && declared <= MAX_STORED) {
    bytes = new Uint8Array(await request.arrayBuffer());
    stream = new Blob([bytes]).stream();
  }

  const result = await check(stream, declared, bytes, fields, env);
  if (result.ok) {
    result.queued = true;
    if (ctx && ctx.waitUntil) ctx.waitUntil(dispatch(env, result.id));
  }
  return json(result, result.ok ? 200 : 422);
}

async function images(request, env) {
  let form;
  try {
    form = await request.formData();
  } catch {
    return json({ ok: false, reasons: ["The pictures could not be read."] }, 400);
  }

  const id = text(form.get("id"));
  const hash = text(form.get("sha256"));
  const banner = form.get("banner");
  const shots = form.getAll("screenshots").filter((item) => typeof item !== "string");
  async function refuse(reasons, status) {
    return json({ ok: false, reasons }, status);
  }

  let stored = await env.SUBMISSIONS.get("mod:" + id);
  for (let tries = 0; !stored && tries < 3; tries += 1) {
    await new Promise((resolve) => setTimeout(resolve, 400));
    stored = await env.SUBMISSIONS.get("mod:" + id);
  }

  let record = null;
  if (stored) {
    record = JSON.parse(stored);
    if (record.sha256 !== hash) {
      return refuse(["That is not the file that was just uploaded."], 409);
    }
  }

  let hasBanner = false;
  if (banner && typeof banner !== "string") {
    if (banner.size > MAX_IMAGE) return refuse(["The banner is larger than 5 MB."], 413);
    const bytes = new Uint8Array(await banner.arrayBuffer());
    const type = imageType(bytes);
    if (!type) {
      return refuse([
        "The banner is not a JPEG, PNG or WebP image. A photo straight from a phone camera is often HEIC; pick a screenshot or a JPEG instead.",
      ], 422);
    }
    await env.SUBMISSIONS.put("asset:" + id + ":banner", bytes, { metadata: { type } });
    hasBanner = true;
  }

  if (shots.length > MAX_SHOTS) return refuse([`Up to ${MAX_SHOTS} screenshots.`], 422);

  for (let index = 0; index < shots.length; index += 1) {
    const shot = shots[index];
    if (shot.size > MAX_IMAGE) return refuse(["A screenshot is larger than 5 MB."], 413);
    const bytes = new Uint8Array(await shot.arrayBuffer());
    const type = imageType(bytes);
    if (!type) return refuse(["A screenshot is not a JPEG, PNG or WebP image."], 422);
    await env.SUBMISSIONS.put("asset:" + id + ":shot:" + (index + 1), bytes, { metadata: { type } });
  }

  const pictures = {
    sha256: hash,
    banner: hasBanner || Boolean(record && record.banner),
    screenshots: shots.length,
  };
  await env.SUBMISSIONS.put("pics:" + id, JSON.stringify(pictures));

  if (record) {
    record.banner = pictures.banner;
    record.screenshots = pictures.screenshots;
    await env.SUBMISSIONS.put("mod:" + id, JSON.stringify(record));
  }

  return json({ ok: true, id, banner: pictures.banner, screenshots: pictures.screenshots });
}

async function check(stream, size, bytes, fields, env) {
  const uploaded = await inspect(stream, size);
  if (uploaded.problem) return fail([uploaded.problem]);

  const source = text(uploaded.meta && uploaded.meta.source) || fields.source;
  let published = null;

  if (source) {
    let target;
    try {
      target = await resolveSource(source, env);
    } catch (error) {
      return fail([error.message]);
    }

    try {
      const response = await fetch(target.url, {
        redirect: "follow",
        headers: { "user-agent": "smod-upload" },
        signal: AbortSignal.timeout(120000),
      });
      if (!response.ok) throw new Error(`The source answered ${response.status}.`);
      const length = Number(response.headers.get("content-length") || 0);
      if (length > MAX_UPLOAD) throw new Error("The file at the source is larger than 45 MB.");
      published = await inspect(response.body, length);
    } catch (error) {
      return fail([error.message]);
    }
    if (published.problem) return fail([published.problem]);
  }

  return finish(uploaded, published, source, bytes, fields, env);
}

async function repo(request, env, ctx) {
  const ip = request.headers.get("CF-Connecting-IP") || "unknown";
  if (await overLimit(env, ip)) {
    return json({ ok: false, reasons: ["Too many uploads from this connection. Try again in an hour."] }, 429);
  }

  const query = new URL(request.url).searchParams;
  const fields = {
    source: text(query.get("source")),
    name: text(query.get("name")),
    author: text(query.get("author")),
    version: text(query.get("version")),
    license: text(query.get("license")),
    min_client: text(query.get("min_client")),
    description: text(query.get("description")),
  };

  if (!/^https:\/\/(www\.)?github\.com\/[^/\s]+\/[^/\s#?]+\/?$/.test(fields.source)) {
    return json({ ok: false, reasons: ["Paste the address of the repository, like https://github.com/you/your-mod."] }, 422);
  }

  let target;
  try {
    target = await resolveSource(fields.source, env);
  } catch (error) {
    return json({ ok: false, reasons: [error.message] }, 422);
  }

  let published;
  try {
    const response = await fetch(target.url, {
      redirect: "follow",
      headers: { "user-agent": "smod-upload" },
      signal: AbortSignal.timeout(120000),
    });
    if (!response.ok) throw new Error(`The release answered ${response.status}.`);
    const length = Number(response.headers.get("content-length") || 0);
    if (length > MAX_UPLOAD) throw new Error("The release is larger than 45 MB.");
    published = await inspect(response.body, length);
  } catch (error) {
    return json({ ok: false, reasons: [error.message] }, 422);
  }
  if (published.problem) return json({ ok: false, reasons: [published.problem] }, 422);

  const result = await finish(published, null, fields.source, null, fields, env);
  if (result.ok) {
    result.queued = true;
    if (ctx && ctx.waitUntil) ctx.waitUntil(dispatch(env, result.id));
  }
  return json(result, result.ok ? 200 : 422);
}

async function finish(uploaded, published, source, bytes, fields, env) {
  const meta = uploaded.meta || {};
  const manifest = uploaded.manifest || {};
  const reasons = [];

  if (!uploaded.manifest) reasons.push(`The package has no ${MANIFEST}.`);
  if (reasons.length) return fail(reasons);

  const id = text(meta.id) || text(manifest.id);
  const version = fields.version || text(meta.version) || text(manifest.version);
  const author = fields.author || text(meta.author) || text(manifest.authors);
  const license = fields.license || text(meta.license) || text(manifest.license);
  const minClient = fields.min_client || text(meta.min_client);
  const name = fields.name || text(meta.name) || text(manifest.name) || id;
  const description = fields.description || text(meta.description) || text(manifest.description);

  if (uploaded.meta) {
    for (const field of ["id", "version"]) {
      if (!text(meta[field])) reasons.push(`${META} has no "${field}".`);
    }
  }
  if (!id) reasons.push(`${MANIFEST} has no id.`);
  if (!version) reasons.push(`${MANIFEST} has no version.`);
  if (!source && uploaded.size > MAX_STORED) {
    reasons.push("Without an address to check against, the site has to keep the file itself, and that only goes up to 25 MB. Add the address where this file is published.");
  }
  if (reasons.length) return fail(reasons);

  if (!ID.test(id)) reasons.push(`The id "${id}" has to be lowercase letters, digits, - or _.`);
  if (!VERSION.test(version)) reasons.push(`The version "${version}" has to look like 1.0.0.`);
  if (minClient && !VERSION.test(minClient)) {
    reasons.push(`The version it is made for "${minClient}" has to look like 0.9.3.`);
  }
  if (uploaded.meta && manifest.id && manifest.id !== text(meta.id)) {
    reasons.push(`${META} says id "${text(meta.id)}" but ${MANIFEST} says "${manifest.id}".`);
  }
  if (uploaded.meta && manifest.version && manifest.version !== text(meta.version)) {
    reasons.push(`${META} says version "${text(meta.version)}" but ${MANIFEST} says "${manifest.version}".`);
  }
  if (reasons.length) return fail(reasons);

  if (published && uploaded.hash !== published.hash) {
    const there = published.meta && published.meta.version ? ` (version ${published.meta.version})` : "";
    return fail([
      `The file does not match the one published at ${source}${there}.`,
      `Uploaded ${uploaded.hash}`,
      `Published ${published.hash}`,
    ]);
  }

  const previous = await env.SUBMISSIONS.get("mod:" + id);
  if (previous) {
    const old = JSON.parse(previous);
    if (compareVersions(old.version, version) > 0) {
      return fail([`Version ${old.version} is already listed. Upload a newer version.`]);
    }
  }

  if (name.length < 2 || name.length > 40) {
    return fail(["The mod name has to be 2 to 40 characters."]);
  }

  const record = {
    id,
    name,
    version,
    author,
    license,
    min_client: minClient,
    source,
    description,
    icon: text(meta.icon),
    sha256: uploaded.hash,
    size: uploaded.size,
    filename: id + "-" + version + ".smod",
    banner: false,
    screenshots: 0,
    stored: !source,
    submitted_at: new Date().toISOString(),
  };

  if (!source && !bytes) {
    return fail(["The site has to keep a file with no address, and this one did not come through. Add the address where it is published, or try again."]);
  }
  if (!source && bytes) {
    await env.SUBMISSIONS.put("asset:" + id + ":package", bytes, { metadata: { type: "application/zip" } });
  }

  await env.SUBMISSIONS.put("mod:" + id, JSON.stringify(record));

  return {
    ok: true,
    id,
    name: record.name,
    version,
    author: record.author,
    license: record.license,
    min_client: record.min_client,
    sha256: uploaded.hash,
    size: uploaded.size,
    stored: record.stored,
  };
}

/* One pass over the package: its SHA-256, and the two files inside it that
   matter. Nothing else is kept, so a 100 MB package costs about as much
   memory as a small one. */
async function inspect(stream, size) {
  let hash = "";
  let zip = new ZipEntries();
  let total = 0;

  if (size > 0 && size <= MAX_UPLOAD) {
    const bytes = new Uint8Array(await new Response(stream).arrayBuffer());
    total = bytes.length;
    const digest = await crypto.subtle.digest("SHA-256", bytes);
    hash = Array.from(new Uint8Array(digest)).map((byte) => byte.toString(16).padStart(2, "0")).join("");
    zip.push(bytes);
    zip.finish();
  } else {
    const rolling = new Sha256();
    for await (const chunk of stream) {
      total += chunk.length;
      rolling.update(chunk);
      zip.push(chunk);
      if (zip.done) break;
    }
    if (!zip.done) zip.finish();
    hash = rolling.hex();
  }

  if (zip.problem) return { problem: zip.problem, size: total };

  let meta = null;
  if (zip.entries.has(META)) {
    try {
      meta = JSON.parse(new TextDecoder().decode(await unzip(zip.entries.get(META))));
    } catch {
      return { problem: `${META} is not valid JSON.`, size: total };
    }
  }

  let manifest = null;
  if (zip.entries.has(MANIFEST)) {
    manifest = parseToml(new TextDecoder().decode(await unzip(zip.entries.get(MANIFEST))));
  }

  return { hash, meta, manifest, size: total };
}

class ZipEntries {
  constructor() {
    this.entries = new Map();
    this.state = "header";
    this.need = 30;
    this.buffer = new Uint8Array(0);
    this.skip = 0;
    this.current = null;
    this.done = false;
    this.central = false;
    this.problem = "";
  }

  push(chunk) {
    let index = 0;
    while (index < chunk.length && !this.done && !this.problem) {
      if (this.state === "skip") {
        const take = Math.min(this.skip, chunk.length - index);
        if (this.current) this.current.parts.push(chunk.subarray(index, index + take));
        this.skip -= take;
        index += take;
        if (this.skip === 0) {
          this.keep();
          this.reset(30, "header");
        }
        continue;
      }

      const take = Math.min(this.need - this.buffer.length, chunk.length - index);
      this.buffer = join(this.buffer, chunk.subarray(index, index + take));
      index += take;
      if (this.buffer.length < this.need) break;

      if (this.state === "header") {
        const view = new DataView(this.buffer.buffer, this.buffer.byteOffset, this.buffer.byteLength);
        const signature = view.getUint32(0, true);
        if (signature === 0x02014b50) {
          this.central = true;
          this.done = true;
          break;
        }
        if (signature !== 0x04034b50) {
          this.problem = "The file is not a .smod package.";
          break;
        }
        this.header = {
          flags: view.getUint16(6, true),
          method: view.getUint16(8, true),
          size: view.getUint32(18, true),
          name: view.getUint16(26, true),
          extra: view.getUint16(28, true),
        };
        this.reset(this.header.name, "name");
        continue;
      }

      if (this.state === "name") {
        this.header.path = new TextDecoder().decode(this.buffer);
        this.reset(this.header.extra, "extra");
        continue;
      }

      if (this.state === "extra") {
        const header = this.header;
        if (header.flags & 0x08 && header.size === 0) {
          this.problem = "The package does not say how big its files are; rebuild it with a normal zip.";
          break;
        }
        const wanted = header.path === META || header.path === MANIFEST;
        this.current = wanted ? { path: header.path, method: header.method, parts: [] } : null;
        this.skip = header.size;
        this.state = "skip";
        if (this.skip === 0) {
          this.keep();
          this.reset(30, "header");
        }
      }
    }
  }

  reset(need, state) {
    this.need = need;
    this.state = state;
    this.buffer = new Uint8Array(0);
  }

  keep() {
    if (!this.current) return;
    this.entries.set(this.current.path, {
      method: this.current.method,
      bytes: join(new Uint8Array(0), ...this.current.parts),
    });
    this.current = null;
  }

  finish() {
    if (!this.central && this.state === "header" && this.buffer.length > 0) {
      this.problem = "The file is not a .smod package.";
    }
    this.done = true;
  }
}

async function unzip(entry) {
  if (entry.method === 0) return entry.bytes;
  const stream = new Blob([entry.bytes]).stream().pipeThrough(new DecompressionStream("deflate-raw"));
  return new Uint8Array(await new Response(stream).arrayBuffer());
}

function join(first, ...rest) {
  const parts = [first, ...rest].filter((part) => part && part.length);
  const total = parts.reduce((sum, part) => sum + part.length, 0);
  const out = new Uint8Array(total);
  let offset = 0;
  for (const part of parts) {
    out.set(part, offset);
    offset += part.length;
  }
  return out;
}

class Sha256 {
  constructor() {
    this.state = [0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19];
    this.buffer = new Uint8Array(64);
    this.length = 0;
    this.total = 0;
  }

  update(chunk) {
    this.total += chunk.length;
    let index = 0;
    if (this.length) {
      const take = Math.min(64 - this.length, chunk.length);
      this.buffer.set(chunk.subarray(0, take), this.length);
      this.length += take;
      index = take;
      if (this.length < 64) return;
      this.block(this.buffer, 0);
      this.length = 0;
    }
    while (index + 64 <= chunk.length) {
      this.block(chunk, index);
      index += 64;
    }
    if (index < chunk.length) {
      this.buffer.set(chunk.subarray(index), 0);
      this.length = chunk.length - index;
    }
  }

  block(bytes, offset) {
    const words = new Uint32Array(64);
    const view = new DataView(bytes.buffer, bytes.byteOffset + offset, 64);
    for (let i = 0; i < 16; i += 1) words[i] = view.getUint32(i * 4);
    for (let i = 16; i < 64; i += 1) {
      const a = words[i - 15];
      const b = words[i - 2];
      const s0 = ((a >>> 7) | (a << 25)) ^ ((a >>> 18) | (a << 14)) ^ (a >>> 3);
      const s1 = ((b >>> 17) | (b << 15)) ^ ((b >>> 19) | (b << 13)) ^ (b >>> 10);
      words[i] = (words[i - 16] + s0 + words[i - 7] + s1) >>> 0;
    }

    let [a, b, c, d, e, f, g, h] = this.state;
    for (let i = 0; i < 64; i += 1) {
      const s1 = ((e >>> 6) | (e << 26)) ^ ((e >>> 11) | (e << 21)) ^ ((e >>> 25) | (e << 7));
      const ch = (e & f) ^ (~e & g);
      const t1 = (h + s1 + ch + K[i] + words[i]) >>> 0;
      const s0 = ((a >>> 2) | (a << 30)) ^ ((a >>> 13) | (a << 19)) ^ ((a >>> 22) | (a << 10));
      const maj = (a & b) ^ (a & c) ^ (b & c);
      const t2 = (s0 + maj) >>> 0;
      h = g;
      g = f;
      f = e;
      e = (d + t1) >>> 0;
      d = c;
      c = b;
      b = a;
      a = (t1 + t2) >>> 0;
    }
    this.state = [a, b, c, d, e, f, g, h].map((word, i) => (this.state[i] + word) >>> 0);
  }

  hex() {
    const tail = new Uint8Array(((this.length < 56 ? 56 : 120) - this.length) + 8);
    tail[0] = 0x80;
    const bits = this.total * 8;
    const view = new DataView(tail.buffer);
    view.setUint32(tail.length - 8, Math.floor(bits / 4294967296));
    view.setUint32(tail.length - 4, bits >>> 0);
    const length = this.length;
    this.update(tail);
    this.total -= tail.length;
    this.length = 0;
    return this.state.map((word) => word.toString(16).padStart(8, "0")).join("");
  }
}

const K = new Uint32Array([
  0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
  0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
  0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
  0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
  0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
  0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
  0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
  0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
]);

async function queue(env) {
  const list = await env.SUBMISSIONS.list({ prefix: "mod:" });
  const items = [];
  for (const key of list.keys) {
    const value = await env.SUBMISSIONS.get(key.name);
    if (!value) continue;
    const item = JSON.parse(value);
    const pictures = await env.SUBMISSIONS.get("pics:" + item.id);
    if (pictures) {
      const held = JSON.parse(pictures);
      if (held.sha256 === item.sha256) {
        item.banner = Boolean(item.banner || held.banner);
        item.screenshots = Math.max(item.screenshots || 0, held.screenshots || 0);
      }
    }
    items.push(item);
  }
  items.sort((a, b) => (a.submitted_at < b.submitted_at ? 1 : -1));
  return json({ count: items.length, items });
}

async function file(path, env) {
  const cut = path.lastIndexOf("/");
  if (cut < 1) return json({ ok: false, reasons: ["Not found."] }, 404);

  const id = path.slice(0, cut);
  const name = path.slice(cut + 1);
  const key =
    name === "banner" ? `asset:${id}:banner` :
    name === "package" ? `asset:${id}:package` :
    `asset:${id}:shot:${name.replace(/\D/g, "")}`;
  const stored = await env.SUBMISSIONS.getWithMetadata(key, "arrayBuffer");
  if (!stored.value) return json({ ok: false, reasons: ["Not found."] }, 404);

  return new Response(stored.value, {
    headers: {
      "content-type": (stored.metadata && stored.metadata.type) || "application/octet-stream",
      "cache-control": "public, max-age=300",
    },
  });
}

function imageType(bytes) {
  if (bytes[0] === 0xff && bytes[1] === 0xd8 && bytes[2] === 0xff) return "image/jpeg";
  if (bytes[0] === 0x89 && bytes[1] === 0x50 && bytes[2] === 0x4e && bytes[3] === 0x47) return "image/png";
  if (bytes[8] === 0x57 && bytes[9] === 0x45 && bytes[10] === 0x42 && bytes[11] === 0x50) return "image/webp";
  return "";
}

async function dispatch(env, id) {
  if (!env.GITHUB_REPO || !env.GITHUB_TOKEN) return false;
  try {
    const response = await fetch(`https://api.github.com/repos/${env.GITHUB_REPO}/dispatches`, {
      method: "POST",
      headers: {
        authorization: `Bearer ${env.GITHUB_TOKEN}`,
        accept: "application/vnd.github+json",
        "content-type": "application/json",
        "user-agent": "smod-upload",
      },
      body: JSON.stringify({ event_type: "mod-upload", client_payload: { id } }),
      signal: AbortSignal.timeout(10000),
    });
    return response.status === 204;
  } catch {
    return false;
  }
}

async function overLimit(env, ip) {
  const key = "rate:" + ip;
  const count = Number((await env.SUBMISSIONS.get(key)) || 0) + 1;
  await env.SUBMISSIONS.put(key, String(count), { expirationTtl: 3600 });
  return count > MAX_PER_HOUR;
}

async function resolveSource(source, env) {
  let url;
  try {
    url = new URL(source);
  } catch {
    throw new Error(`The source "${source}" is not a link.`);
  }
  if (url.protocol !== "https:") throw new Error("The source has to be an https link.");
  if (PRIVATE_HOST.test(url.hostname)) throw new Error("The source has to be a public address.");

  const parts = url.pathname.split("/").filter(Boolean);
  const github = url.hostname === "github.com" || url.hostname === "www.github.com";
  if (github && parts.length === 2) {
    return await latestRelease(parts[0], parts[1], env);
  }
  return { url: source };
}

async function latestRelease(owner, repo, env) {
  const headers = { accept: "application/vnd.github+json", "user-agent": "smod-upload" };
  if (env && env.GITHUB_TOKEN) headers.authorization = `Bearer ${env.GITHUB_TOKEN}`;
  const response = await fetch(`https://api.github.com/repos/${owner}/${repo}/releases/latest`, {
    headers,
    signal: AbortSignal.timeout(20000),
  });
  const name = `github.com/${owner}/${repo}`;

  if (response.status === 404) throw new Error(`No release was found at ${name}.`);
  if (!response.ok) throw new Error(`GitHub answered ${response.status} for ${name}.`);

  const release = await response.json();
  const asset = (release.assets || []).find((item) => item.name.toLowerCase().endsWith(".smod"));
  if (!asset) throw new Error(`The latest release at ${name} has no .smod file.`);
  return { url: asset.browser_download_url };
}

function parseToml(text) {
  const out = {};
  for (const line of text.split("\n")) {
    const key = /^\s*(id|name|version|license)\s*=\s*"([^"]*)"/.exec(line);
    if (key) out[key[1]] = key[2];
    const authors = /^\s*authors\s*=\s*\[\s*"([^"]*)"/.exec(line);
    if (authors) out.authors = authors[1];
  }
  return out;
}

function compareVersions(a, b) {
  const left = a.split(/[-+]/)[0].split(".").map(Number);
  const right = b.split(/[-+]/)[0].split(".").map(Number);
  for (let index = 0; index < 3; index += 1) {
    if ((left[index] || 0) !== (right[index] || 0)) return (left[index] || 0) - (right[index] || 0);
  }
  return 0;
}

function text(value) {
  return typeof value === "string" ? value.trim() : "";
}

function fail(reasons) {
  return { ok: false, reasons };
}

function json(body, status = 200) {
  return new Response(JSON.stringify(body, null, 2), {
    status,
    headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" },
  });
}

function html() {
  return new Response(PAGE, {
    headers: { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" },
  });
}

const PAGE = `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>Starling Mods — upload</title>
<meta name="theme-color" content="#07080A">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Public+Sans:wght@300..800&display=swap" rel="stylesheet">
<style>
:root{color-scheme:dark;--bg:#07080A;--ink:#F3EFE4;--mut:rgba(243,239,228,.68);--dim:rgba(243,239,228,.42);--vio:#F3EFE4}
*{box-sizing:border-box}
[hidden]{display:none!important}
html{min-height:100%;background:var(--bg);-webkit-text-size-adjust:100%;-webkit-tap-highlight-color:transparent}
body{min-height:100vh;margin:0;color:var(--ink);font-family:'Public Sans',system-ui,-apple-system,sans-serif;font-size:15px;-webkit-font-smoothing:antialiased;overflow-x:hidden;background:radial-gradient(ellipse 650px 460px at 92% 0%,rgba(108,75,255,.18),transparent 70%),radial-gradient(ellipse 560px 440px at 0% 45%,rgba(43,75,255,.11),transparent 75%),var(--bg)}
a{color:inherit;text-decoration:none}
.shell{width:100%;max-width:820px;margin:0 auto;padding:0 22px}
.nav{height:64px;display:flex;align-items:center;justify-content:space-between}
.wordmark{font-size:19px;font-weight:700;letter-spacing:-.055em}
.wordmark span{color:var(--dim);font-weight:400;letter-spacing:-.02em}
.chip{display:inline-flex;align-items:center;gap:8px;min-height:34px;padding:0 13px;border-radius:999px;font-size:12px;color:var(--mut);background:rgba(243,239,228,.07)}
.chip b{font-weight:600;color:var(--ink)}
.head{padding:40px 0 24px}
h1{font-size:clamp(56px,15vw,92px);line-height:.92;letter-spacing:-.075em;font-weight:650;margin:0 0 14px}
.sub{font-size:15px;line-height:1.6;color:var(--mut);max-width:44ch;margin:0}
.note{margin:22px 0 0;padding:14px 16px;border-radius:12px;font-size:12px;line-height:1.65;color:var(--dim);background:rgba(243,239,228,.045)}
.note b{color:var(--mut);font-weight:600}
.panel{margin:26px 0 40px;padding:22px;border-radius:18px;background:rgba(243,239,228,.035)}
.panel-head{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:16px}
.modes{display:flex;gap:8px;margin:0 0 18px}
.mode{flex:1;min-height:42px;border:0;border-radius:10px;background:rgba(243,239,228,.06);color:var(--mut);font:500 13px 'Public Sans',system-ui,sans-serif;cursor:pointer;transition:background .2s,color .2s}
.mode.on{background:rgba(243,239,228,.14);color:var(--ink)}
form[data-mode=repo] .only-file{display:none}
form[data-mode=file] .only-repo{display:none}
.label{font-size:12.5px;font-weight:500;color:var(--vio);margin:0}
.muted{font-size:13px;line-height:1.6;color:var(--mut);margin:0 0 14px}
form{display:grid;gap:14px}
.field{display:grid;gap:7px}
.field > span{font-size:12.5px;color:var(--mut)}
input[type=text],textarea{width:100%;min-height:48px;padding:0 15px;border:0;border-radius:10px;background:rgba(243,239,228,.07);color:var(--ink);font:15px 'Public Sans',system-ui,sans-serif;outline:none;transition:background .2s}
textarea{min-height:96px;padding:12px 15px;line-height:1.55;resize:vertical}
input[type=text]::placeholder,textarea::placeholder{color:var(--dim)}
input[type=text]:focus,textarea:focus{background:rgba(243,239,228,.15)}
.filewrap{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
.filebtn{display:inline-flex;align-items:center;min-height:44px;padding:0 16px;border-radius:10px;font-size:13px;color:var(--mut);cursor:pointer;background:rgba(243,239,228,.07);transition:background .2s,color .2s}
.filebtn:hover{background:rgba(243,239,228,.15);color:var(--ink)}
input[type=file]{position:absolute;width:1px;height:1px;opacity:0;pointer-events:none}
.fileinfo{font-size:12.5px;color:var(--dim);line-height:1.5}
.banner{margin-top:10px;width:100%;aspect-ratio:3/1;object-fit:cover;border-radius:10px;background:rgba(243,239,228,.06)}
.shots{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px}
.shots img{width:78px;height:78px;object-fit:cover;border-radius:10px;background:rgba(243,239,228,.06)}
.btn{display:inline-flex;align-items:center;justify-content:center;min-height:48px;padding:0 20px;border:0;border-radius:10px;background:rgba(243,239,228,.08);color:var(--ink);font:600 14px 'Public Sans',system-ui,sans-serif;cursor:pointer;transition:opacity .2s,translate .15s,background .2s}
.btn:active{translate:0 1px}
.btn.primary{background:var(--vio);color:#0B0A12}
.btn[disabled]{opacity:.5;cursor:default}
.btn.ghost{min-height:40px;padding:0 14px;font-size:13px;font-weight:500;color:var(--mut);background:rgba(243,239,228,.08)}
.btn.ghost:hover{background:rgba(243,239,228,.16);color:var(--ink)}
.errors{display:grid;gap:6px;padding:11px 13px;border-radius:10px;background:rgba(255,120,120,.13);color:#FFC2C2;font-size:13px;line-height:1.5;margin:0}
.errors:empty{display:none}
.ok{color:#B6EDC4;background:rgba(120,220,150,.1);border-radius:10px;padding:11px 13px;font-size:13px;line-height:1.5;margin:0}
.rules{margin:2px 0 0;padding:0 0 0 17px;color:var(--dim);font-size:12px;line-height:1.75}
.listhead{display:flex;align-items:baseline;justify-content:space-between;padding:0 2px 14px}
.count{font-size:12px;color:var(--dim)}
#mods{display:grid;gap:10px}
.mod{display:block;padding:16px;border-radius:14px;background:rgba(243,239,228,.035)}
.modcover{display:block;width:100%;aspect-ratio:3/1;object-fit:cover;border-radius:12px;margin:0 0 14px;background:rgba(243,239,228,.06)}
.modbody{min-width:0;flex:1}
.modname{font-size:19px;font-weight:600;letter-spacing:-.03em;margin:0 0 3px;display:flex;align-items:baseline;gap:8px;flex-wrap:wrap}
.modver{font-size:11px;font-weight:500;color:var(--dim)}
.moddesc{font-size:13.5px;line-height:1.6;color:var(--mut);margin:6px 0 10px}
.meta{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.by{font-size:11.5px;color:rgba(243,239,228,.6)}
.act{display:inline-flex;align-items:center;min-height:34px;padding:0 13px;border:0;border-radius:999px;font-size:12px;color:var(--mut);background:rgba(243,239,228,.08);font-family:inherit;cursor:pointer;transition:background .2s,color .2s}
.act:hover{color:var(--ink);background:rgba(243,239,228,.16)}
.badge{display:inline-flex;align-items:center;min-height:34px;padding:0 13px;border-radius:999px;font-size:11.5px;color:var(--dim);background:rgba(243,239,228,.05)}
.empty{padding:20px 2px;color:var(--dim);font-size:13px}
footer{display:flex;justify-content:space-between;gap:14px;padding:26px 0 40px;margin-top:30px;font-size:11.5px;color:var(--dim)}
@media(max-width:520px){h1{font-size:clamp(52px,17vw,74px)}.panel{padding:18px}.mod{gap:13px;padding:15px}.modicon{flex-basis:42px;width:42px;height:42px;border-radius:11px}}
</style>
</head>
<body>
<div class="shell">
  <nav class="nav">
    <a class="wordmark" href="/">Starling <span>/ mods</span></a>
    <div id="who"></div>
  </nav>

  <header class="head">
    <h1>Mods</h1>
    <p class="sub">Community-built additions for Starling, collected in one place.</p>
    <p class="note"><b>Checked, not reviewed.</b> Every upload is compared with the file published at the address written inside it. A file that matches is listed; one that does not is refused, with the reason. Nobody has to approve it first.</p>
  </header>

  <section class="panel">
    <div class="panel-head">
      <p class="label">Submit a mod</p>
      <div id="who2"></div>
    </div>

    <div class="modes">
      <button class="mode on" id="mode-file" type="button">Upload a file</button>
      <button class="mode" id="mode-repo" type="button">Paste a repo link</button>
    </div>

    <form id="form" data-mode="file">
      <div class="field only-file">
        <span>Mod file</span>
        <div class="filewrap">
          <label class="filebtn" for="file">Choose a file</label>
          <input type="file" id="file" name="file">
          <span class="fileinfo" id="fileinfo">No file chosen</span>
        </div>
      </div>
      <div id="meta-fields" hidden>
        <label class="field"><span>Mod name</span><input type="text" name="name" maxlength="40" autocomplete="off"></label>
        <label class="field"><span>Author</span><input type="text" name="author" maxlength="32" autocomplete="off"></label>
        <label class="field"><span>Version</span><input type="text" name="version" maxlength="24" autocomplete="off"></label>
        <label class="field"><span>License</span><input type="text" name="license" maxlength="40" autocomplete="off"></label>
        <label class="field"><span>Made for</span><input type="text" name="min_client" maxlength="24" autocomplete="off"></label>
        <label class="field"><span>Description</span><textarea name="description" rows="4" maxlength="400"></textarea></label>
        <p class="fileinfo" style="margin:6px 0 0">Filled in from the package. Change anything that is wrong, or type what the package left out.</p>
      </div>
      <label class="field"><span>Source</span><input type="text" name="source" placeholder="https://github.com/you/your-mod" autocomplete="off"></label>
      <p class="fileinfo only-file" style="margin:-4px 0 0">Where this same file is published: a repository, or a link straight to the .smod. With an address, the file is checked against it and later versions are picked up on their own. Without one, the site keeps the file itself, up to 25 MB, and a new version only arrives when you upload it here.</p>
      <p class="fileinfo only-repo" style="margin:-4px 0 0">The repository above is read for its latest release: no file to upload, and every new release is picked up on its own.</p>
      <div class="field">
        <span>Banner</span>
        <div class="filewrap">
          <label class="filebtn" for="banner">Choose an image</label>
          <input type="file" id="banner" name="banner" accept="image/*">
          <span class="fileinfo" id="bannerinfo">Optional. Cropped to 1200×400 for you.</span>
        </div>
        <img class="banner" id="bannerpreview" alt="" hidden>
      </div>
      <div class="field">
        <span>Screenshots</span>
        <div class="filewrap">
          <label class="filebtn" for="shots">Add screenshots</label>
          <input type="file" id="shots" name="screenshots" accept="image/*" multiple>
          <span class="fileinfo" id="shotsinfo">Optional. Up to 6.</span>
        </div>
        <div class="shots" id="shotpreviews"></div>
      </div>
      <div class="errors" id="errors"></div>
      <p class="ok" id="ok" hidden></p>
      <div><button class="btn primary" id="publish" type="submit" style="width:100%">Publish</button></div>
      <ul class="rules">
        <li>The file has to be a real .smod: a zip with sunrise-mod.toml at its root.</li>
        <li>Up to 45 MB. The id comes from that file; the rest is filled in from it, and you can change anything before publishing.</li>
        <li>The address has to answer, and the file there has to be this one exactly.</li>
        <li>mod-meta.json inside the package is optional. When it is there, it wins and has to agree with sunrise-mod.toml.</li>
      </ul>
    </form>
  </section>

  <section>
    <div class="listhead">
      <p class="label">In the index</p>
      <span class="count" id="count"></span>
    </div>
    <div id="mods"><p class="empty">Loading…</p></div>
  </section>

  <footer>
    <span>Starling / mods</span>
    <span id="foot">upload</span>
  </footer>
</div>

<script>
(function(){
  var $ = function(s){ return document.querySelector(s); };
  var banner = null;
  var shots = [];

  function el(tag, cls, text){
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined) n.textContent = text;
    return n;
  }
  function fmtSize(n){
    if (n < 1024) return n + ' B';
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
    return (n / 1024 / 1024).toFixed(1) + ' MB';
  }
  function showErrors(node, list){
    node.textContent = '';
    (list || []).forEach(function(m){ node.appendChild(el('div', '', m)); });
  }

  function shrink(file, width, height, cover){
    return new Promise(function(resolve){
      var settled = false;
      function finish(blob){ if (!settled){ settled = true; resolve(blob); } }
      setTimeout(function(){ finish(null); }, 8000);
      var url = URL.createObjectURL(file);
      var img = new Image();
      img.onload = function(){
        try {
          var ratio = cover
            ? Math.max(width / img.width, height / img.height)
            : Math.min(1, width / img.width);
          var w = Math.round(img.width * ratio);
          var h = Math.round(img.height * ratio);
          var canvas = document.createElement('canvas');
          canvas.width = width;
          canvas.height = height;
          var ctx = canvas.getContext('2d');
          ctx.fillStyle = '#07080A';
          ctx.fillRect(0, 0, width, height);
          ctx.drawImage(img, Math.round((width - w) / 2), Math.round((height - h) / 2), w, h);
          canvas.toBlob(function(blob){ URL.revokeObjectURL(url); finish(blob); }, 'image/jpeg', 0.85);
        } catch (error) {
          URL.revokeObjectURL(url);
          finish(null);
        }
      };
      img.onerror = function(){ URL.revokeObjectURL(url); finish(null); };
      img.src = url;
    });
  }

  function renderMods(mods){
    var box = $('#mods');
    box.textContent = '';
    $('#count').textContent = mods.length ? mods.length + (mods.length === 1 ? ' mod' : ' mods') : '';
    if (!mods.length){
      box.appendChild(el('p', 'empty', 'Nothing published yet.'));
      return;
    }
    mods.forEach(function(m){
      var card = el('article', 'mod');
      var picture = m.banner ? '/file/' + encodeURIComponent(m.id) + '/banner' : m.icon;
      if (picture){
        var cover = document.createElement('img');
        cover.className = 'modcover';
        cover.src = picture;
        cover.alt = '';
        cover.addEventListener('error', function(){ cover.remove(); });
        card.appendChild(cover);
      }

      var body = el('div', 'modbody');
      var title = el('h3', 'modname', m.name);
      if (m.version) title.appendChild(el('span', 'modver', 'v' + m.version));
      body.appendChild(title);
      if (m.description) body.appendChild(el('p', 'moddesc', m.description));

      var meta = el('div', 'meta');
      meta.appendChild(el('span', 'by', 'BY ' + m.author));
      var dl = document.createElement('a');
      dl.className = 'act';
      dl.href = m.source;
      dl.rel = 'noopener';
      dl.textContent = 'Download · ' + fmtSize(m.size);
      meta.appendChild(dl);
      if (m.min_client) meta.appendChild(el('span', 'badge', 'Starling ' + m.min_client + '+'));
      body.appendChild(meta);
      card.appendChild(body);
      box.appendChild(card);
    });
  }

  function loadMods(){
    return fetch('/queue').then(function(r){ return r.json(); }).then(function(d){ renderMods(d.items || []); });
  }

  var mode = 'file';
  function setMode(next){
    mode = next;
    $('#form').dataset.mode = next;
    $('#mode-file').classList.toggle('on', next === 'file');
    $('#mode-repo').classList.toggle('on', next === 'repo');
    if (next === 'repo') $('#meta-fields').hidden = true;
    else {
      var chosen = $('#file').files && $('#file').files[0];
      if (chosen) fillMeta(chosen);
    }
    showErrors($('#errors'), []);
  }
  $('#mode-file').addEventListener('click', function(){ setMode('file'); });
  $('#mode-repo').addEventListener('click', function(){ setMode('repo'); });

  function inflate(bytes){
    if (!('DecompressionStream' in window)) return Promise.reject(new Error('no inflate'));
    var stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream('deflate-raw'));
    return new Response(stream).arrayBuffer().then(function(buf){ return new Uint8Array(buf); });
  }

  function zipIndex(buffer){
    var view = new DataView(buffer);
    var u8 = new Uint8Array(buffer);
    var end = -1;
    for (var i = u8.length - 22; i >= 0 && i > u8.length - 66000; i -= 1){
      if (view.getUint32(i, true) === 0x06054b50){ end = i; break; }
    }
    if (end < 0) throw new Error('not a zip');
    var count = view.getUint16(end + 10, true);
    var at = view.getUint32(end + 16, true);
    var found = {};
    for (var n = 0; n < count; n += 1){
      if (view.getUint32(at, true) !== 0x02014b50) break;
      var method = view.getUint16(at + 10, true);
      var packed = view.getUint32(at + 20, true);
      var nameLen = view.getUint16(at + 28, true);
      var extraLen = view.getUint16(at + 30, true);
      var commentLen = view.getUint16(at + 32, true);
      var local = view.getUint32(at + 42, true);
      var name = new TextDecoder().decode(u8.subarray(at + 46, at + 46 + nameLen));
      found[name] = { method: method, packed: packed, local: local };
      at += 46 + nameLen + extraLen + commentLen;
    }
    return found;
  }

  function zipRead(buffer, entry){
    if (!entry) return Promise.resolve(null);
    var view = new DataView(buffer);
    var u8 = new Uint8Array(buffer);
    var nameLen = view.getUint16(entry.local + 26, true);
    var extraLen = view.getUint16(entry.local + 28, true);
    var from = entry.local + 30 + nameLen + extraLen;
    var bytes = u8.subarray(from, from + entry.packed);
    return entry.method === 0 ? Promise.resolve(bytes) : inflate(bytes);
  }

  function tomlValue(text, key){
    var lines = text.split(String.fromCharCode(10));
    for (var i = 0; i < lines.length; i += 1){
      var line = lines[i];
      var at = line.indexOf('=');
      if (at === -1) continue;
      if (line.slice(0, at).trim() !== key) continue;
      var value = line.slice(at + 1).trim();
      if (value.charAt(0) === '"'){
        var close = value.indexOf('"', 1);
        if (close > 0) return value.slice(1, close);
      }
      if (value.charAt(0) === '['){
        var quoted = value.match(/"([^"]*)"/);
        if (quoted) return quoted[1];
      }
    }
    return '';
  }

  function fillMeta(f){
    var block = $('#meta-fields');
    if (!f){ block.hidden = true; return; }
    f.arrayBuffer().then(function(buffer){
      var entries;
      try { entries = zipIndex(buffer); } catch (error) { block.hidden = false; return; }
      return Promise.all([
        zipRead(buffer, entries['mod-meta.json']),
        zipRead(buffer, entries['sunrise-mod.toml'])
      ]).then(function(parts){
        var meta = {};
        try { meta = parts[0] ? JSON.parse(new TextDecoder().decode(parts[0])) : {}; } catch (error) { meta = {}; }
        var toml = parts[1] ? new TextDecoder().decode(parts[1]) : '';
        var pick = function(key){ return (meta[key] || tomlValue(toml, key) || '').trim(); };
        var fields = {
          name: pick('name'), author: pick('author') || pick('authors'),
          version: pick('version'), license: pick('license'),
          min_client: pick('min_client'), description: pick('description')
        };
        Object.keys(fields).forEach(function(key){
          var input = block.querySelector('[name=' + key + ']');
          if (input) input.value = fields[key];
        });
        block.hidden = false;
      });
    }).catch(function(){ block.hidden = false; });
  }

  $('#file').addEventListener('change', function(){
    var f = this.files && this.files[0];
    $('#fileinfo').textContent = f ? f.name + ' · ' + fmtSize(f.size) : 'No file chosen';
    fillMeta(f);
  });

  $('#banner').addEventListener('change', function(){
    var f = this.files && this.files[0];
    banner = null;
    var preview = $('#bannerpreview');
    preview.hidden = true;
    if (!f){ $('#bannerinfo').textContent = 'Optional. Cropped to 1200×400 for you.'; return; }
    $('#bannerinfo').textContent = 'Cropping…';
    shrink(f, 1200, 400, true).then(function(blob){
      if (!blob){
        if (f.type && ['image/jpeg', 'image/png', 'image/webp'].indexOf(f.type) === -1){
          banner = null;
          $('#bannerinfo').textContent = 'That photo is ' + f.type + ', which the site cannot use. Pick a JPEG or a screenshot.';
          return;
        }
        banner = f;
        $('#bannerinfo').textContent = f.name + ' · ' + fmtSize(f.size) + ' (sent as it is)';
        return;
      }
      banner = blob;
      preview.src = URL.createObjectURL(blob);
      preview.hidden = false;
      $('#bannerinfo').textContent = 'banner.jpg · ' + fmtSize(blob.size);
    });
  });

  $('#shots').addEventListener('change', function(){
    var files = Array.prototype.slice.call(this.files || []);
    var box = $('#shotpreviews');
    function say(){ $('#shotsinfo').textContent = shots.length ? shots.length + (shots.length === 1 ? ' screenshot' : ' screenshots') : 'Optional. Up to 6.'; }
    if (!files.length){ say(); return; }
    var room = 6 - shots.length;
    if (room <= 0){ $('#shotsinfo').textContent = 'Up to 6 screenshots.'; return; }
    files = files.slice(0, room);
    $('#shotsinfo').textContent = 'Preparing…';
    Promise.all(files.map(function(f){ return shrink(f, 1600, 900, false); })).then(function(blobs){
      blobs.filter(Boolean).forEach(function(blob){
        shots.push(blob);
        var img = document.createElement('img');
        img.src = URL.createObjectURL(blob);
        img.alt = '';
        box.appendChild(img);
      });
      shots = shots.slice(0, 6);
      say();
    });
  });

  function post(url, body, headers, onProgress){
    return new Promise(function(resolve, reject){
      var xhr = new XMLHttpRequest();
      xhr.open('POST', url);
      Object.keys(headers || {}).forEach(function(key){ xhr.setRequestHeader(key, headers[key]); });
      xhr.timeout = 300000;
      xhr.upload.onprogress = function(event){
        if (onProgress && event.lengthComputable) onProgress(event.loaded / event.total);
      };
      xhr.upload.onload = function(){
        if (onProgress) onProgress(1);
      };
      xhr.onload = function(){
        var data = null;
        try { data = JSON.parse(xhr.responseText); } catch (error) { data = null; }
        if (!data){ reject(new Error('The server answered ' + xhr.status + '.')); return; }
        resolve({ ok: xhr.status >= 200 && xhr.status < 300 && data.ok, d: data });
      };
      xhr.onerror = function(){ reject(new Error('The connection dropped before the upload finished.')); };
      xhr.ontimeout = function(){ reject(new Error('The upload took too long and was stopped. Try again on a better connection.')); };
      xhr.send(body);
    });
  }

  function sendPictures(result, bannerBlob, shotBlobs, attempt){
    if (!bannerBlob && !shotBlobs.length) return Promise.resolve({ ok: true, reasons: [] });
    attempt = attempt || 1;
    var data = new FormData();
    data.append('id', result.id);
    data.append('sha256', result.sha256);
    if (bannerBlob) data.append('banner', bannerBlob, bannerBlob.name || 'banner.jpg');
    shotBlobs.forEach(function(blob, i){ data.append('screenshots', blob, 'screenshot-' + (i + 1) + '.jpg'); });
    return post('/images', data, {})
      .then(function(res){ return { ok: res.ok, reasons: (res.d && res.d.reasons) || [] }; })
      .catch(function(){
        if (attempt >= 3) return { ok: false, reasons: ['The pictures could not be sent.'] };
        return new Promise(function(resolve){ setTimeout(resolve, 1500); })
          .then(function(){ return sendPictures(result, bannerBlob, shotBlobs, attempt + 1); });
      });
  }

  $('#form').addEventListener('submit', function(e){
    e.preventDefault();
    var form = this;
    var btn = $('#publish');
    var ok = $('#ok');
    ok.hidden = true;
    showErrors($('#errors'), []);
    var file = $('#file').files && $('#file').files[0];
    var fields = new FormData(form);
    if (mode === 'file' && !file){ showErrors($('#errors'), ['Choose the .smod file.']); return; }
    if (mode === 'repo' && !(fields.get('source') || '').trim()){
      showErrors($('#errors'), ['Paste the repository address.']);
      return;
    }

    var query = new URLSearchParams();
    var source = (fields.get('source') || '').trim();
    if (source) query.set('source', source);
    if (mode === 'file'){
      ['name', 'author', 'version', 'license', 'min_client', 'description'].forEach(function(key){
        var value = (fields.get(key) || '').toString().trim();
        if (value) query.set(key, value);
      });
    }

    btn.disabled = true;
    btn.textContent = mode === 'repo' ? 'Reading the release…' : 'Uploading…';

    post(mode === 'repo' ? '/repo?' + query.toString() : '/submit?' + query.toString(),
         mode === 'repo' ? undefined : file,
         mode === 'repo' ? {} : { 'content-type': 'application/zip' },
         function(part){
           if (mode === 'repo') return;
           btn.textContent = part >= 1 ? 'Checking the file…' : 'Uploading… ' + Math.round(part * 100) + '%';
         })
      .then(function(res){
        btn.disabled = false;
        btn.textContent = 'Publish';
        if (!res.ok){ showErrors($('#errors'), res.d.reasons || ['Upload failed.']); return; }
        var sentBanner = banner;
        var sentShots = shots.slice();
        form.reset();
        banner = null;
        shots = [];
        $('#fileinfo').textContent = 'No file chosen';
        $('#meta-fields').hidden = true;
        $('#bannerinfo').textContent = 'Optional. Cropped to 1200×400 for you.';
        $('#bannerpreview').hidden = true;
        $('#shotpreviews').textContent = '';
        $('#shotsinfo').textContent = 'Optional. Up to 6.';
        ok.textContent = 'Published. "' + res.d.name + '" ' + res.d.version + ' is in the list below.';
        ok.hidden = false;
        loadMods();
        sendPictures(res.d, sentBanner, sentShots).then(function(pictures){
          if (!pictures.ok) {
            ok.textContent += ' The pictures did not go through. ' + (pictures.reasons.join(' ') || '');
          }
        });
      })
      .catch(function(error){
        btn.disabled = false;
        btn.textContent = 'Publish';
        showErrors($('#errors'), [error.message || 'Upload failed.']);
      });
  });

  loadMods().catch(function(){
    $('#mods').textContent = '';
    $('#mods').appendChild(el('p', 'empty', 'Could not load the mods.'));
  });
})();
</script>
</body>
</html>
`;
