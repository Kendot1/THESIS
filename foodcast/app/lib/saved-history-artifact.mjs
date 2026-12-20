/**
 * @typedef {Pick<import('node:fs').BigIntStats, 'isFile' | 'dev' | 'ino' | 'size' | 'mtimeNs' | 'ctimeNs'>} FileState
 */

function stamp(file) {
  return [file.dev, file.ino, file.size, file.mtimeNs, file.ctimeNs].join(':');
}

/**
 * Cache only the current saved-history file. Missing or changing evidence never
 * inherits records from a previous snapshot.
 *
 * @template Row
 * @param {{
 *   statFile: (path: string) => FileState,
 *   readText: (path: string) => string,
 *   parse: (text: string) => Row[],
 *   onError?: (error: unknown) => void,
 * }} input
 * @returns {(path: string) => Row[]}
 */
export function createSavedHistoryArtifactReader({ statFile, readText, parse, onError }) {
  /** @type {{ path: string, version: string, rows: Row[] } | null} */
  let cache = null;
  return (filePath) => {
    try {
      const before = statFile(filePath);
      if (!before.isFile()) {
        cache = null;
        return [];
      }
      const version = stamp(before);
      if (cache?.path === filePath && cache.version === version) return cache.rows;

      const text = readText(filePath);
      const after = statFile(filePath);
      if (!after.isFile() || stamp(after) !== version) {
        cache = null;
        return [];
      }
      const rows = parse(text);
      cache = { path: filePath, version, rows };
      return rows;
    } catch (error) {
      cache = null;
      const code = error && typeof error === 'object' && 'code' in error ? error.code : null;
      if (code !== 'ENOENT' && code !== 'ENOTDIR') onError?.(error);
      return [];
    }
  };
}
