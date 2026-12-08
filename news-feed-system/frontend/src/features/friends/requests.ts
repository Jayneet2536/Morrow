import { api } from '../../api';

export type Relationship = 'none' | 'sent' | 'received' | 'friends';

export function sendFriendRequest(id: string) {
  return api<void>('social/requests', { method: 'POST', body: { user_id: id } });
}

export async function lookupRelationships(ids: string[], signal: AbortSignal) {
  const batches = [];
  for (let offset = 0; offset < ids.length; offset += 100) {
    batches.push(api<Record<string, Relationship>>('social/relationships', {
      method: 'POST', body: { user_ids: ids.slice(offset, offset + 100) }, signal,
    }));
  }
  return Object.assign({}, ...await Promise.all(batches)) as Record<string, Relationship>;
}
