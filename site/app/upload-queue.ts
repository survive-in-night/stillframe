export type PendingFile = { key: string; id: string; f: File }
let connection: Promise<IDBDatabase> | undefined
function database() {
  return connection ??= new Promise((resolve, reject) => {
    const request = indexedDB.open('stillframe-uploads', 1)
    request.onupgradeneeded = () => request.result.createObjectStore('files', {keyPath:'key'})
    request.onsuccess = () => resolve(request.result)
    request.onerror = () => { connection = undefined; reject(request.error) }
  })
}
async function mutate(action: (store: IDBObjectStore) => void) {
  const db = await database()
  await new Promise<void>((resolve,reject) => {
    const tx = db.transaction('files','readwrite')
    tx.oncomplete = () => resolve()
    tx.onabort = () => reject(tx.error)
    action(tx.objectStore('files'))
  })
}
export const remember = (item: PendingFile) => mutate(store => store.put(item))
export const forget = (key: string) => mutate(store => store.delete(key))
export async function firstPending(): Promise<PendingFile | undefined> {
  const db = await database()
  return new Promise((resolve,reject) => {
    const request = db.transaction('files').objectStore('files').openCursor()
    request.onsuccess = () => resolve(request.result?.value)
    request.onerror = () => reject(request.error)
  })
}

export const paused = () => localStorage.getItem('stillframe-upload-paused') === '1'
export function setPaused(value: boolean) {
  localStorage.setItem('stillframe-upload-paused', value ? '1' : '0')
}
export const generation = () => localStorage.getItem('stillframe-queue-generation')
export async function clearPending() {
  setPaused(true)
  localStorage.setItem('stillframe-queue-generation', crypto.randomUUID())
  await mutate(store => store.clear())
}
export async function pendingCount(): Promise<number> {
  const db = await database()
  return new Promise((resolve,reject) => {
    const req = db.transaction('files').objectStore('files').count()
    req.onsuccess = () => resolve(req.result)
    req.onerror = () => reject(req.error)
  })
}
