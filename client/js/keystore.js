// Private keys on this device: IndexedDB "htidp-keys", one record per account id, and one per
// organisation root ("org:<domain>"). Every private key is a CryptoKey made with
// extractable: false, so the browser stores it and nothing can read its bytes back out.
//
// An account record: { device: {name, kid, sign, seal, signPublic, sealPublic, added},
//                      root: {privateKey, public, kid} | null }
// An org record:     { domain, root: {privateKey, public, kid}, keys: <key set JWS>, revoked: [] }

const DB = "htidp-keys";
const STORE = "keys";

let opening = null;
function db() {
  opening ??= new Promise((resolve, reject) => {
    const req = indexedDB.open(DB, 1);
    req.onupgradeneeded = () => req.result.createObjectStore(STORE);
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
  return opening;
}

async function run(mode, fn) {
  const d = await db();
  return new Promise((resolve, reject) => {
    const tx = d.transaction(STORE, mode);
    const req = fn(tx.objectStore(STORE));
    tx.oncomplete = () => resolve(req?.result);
    tx.onerror = () => reject(tx.error);
    tx.onabort = () => reject(tx.error);
  });
}

export const getKeys = (acctId) => run("readonly", (s) => s.get(acctId)).then((r) => r || null);
export const putKeys = (acctId, rec) => run("readwrite", (s) => s.put(rec, acctId));
export const dropKeys = (acctId) => run("readwrite", (s) => s.delete(acctId));

export const getOrg = (domain) => run("readonly", (s) => s.get("org:" + domain)).then((r) => r || null);
export const putOrg = (rec) => run("readwrite", (s) => s.put(rec, "org:" + rec.domain));
export async function listOrgs() {
  const all = await run("readonly", (s) => s.getAll(IDBKeyRange.bound("org:", "org:￿")));
  return all || [];
}
