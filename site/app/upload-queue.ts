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
