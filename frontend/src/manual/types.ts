import type {IdentityPair, SyncResult} from '../types'

interface Dimensions {width: number; height: number}

export interface ManualDetail {
  asset: string
  kind: string
  path: string
  version: string
  exists: boolean
  fields: Record<string, string>
  nfo_valid: boolean
  nfo?: string
  image: Dimensions | {damaged: true} | null
  image_url?: string
  requirements: {min_width: number; min_height: number}[]
  reasons: string[]
  blocked_fields: string[]
}

export interface ManualCandidate {label: string; nfo?: string; image?: string; error?: string}
export interface ManualCandidateList {items: ManualCandidate[]; message?: string}
export interface ManualChange {fields?: Record<string, string>; nfo?: string; image?: string}
export interface ManualPreview {
  changed: boolean
  fields: Record<string, {before: string; after: string}>
  image: Dimensions | null
  remaining_reasons: string[]
}
export interface ManualResult {
  changed: boolean
  remaining_reasons: string[]
  sync: SyncResult[]
  message: string
}

export interface IdentityMedia {
  tmdb_id: string
  title: string
  originaltitle: string
  year: string
  premiered: string
  plot: string
  ids: Record<string, string>
  poster?: string
}
export interface IdentityDetail extends IdentityPair {
  version: string
  path: string
  kind: string
  nfo: string
  local: IdentityMedia
  backup: boolean
  confirmed: boolean
  emby_mode: string
}
export interface IdentityCandidate {
  media: IdentityMedia
  token: string
  can_patch: boolean
  patch_reason: string
}
export type IdentityMode = 'keep' | 'revoke' | 'replace' | 'patch'
export interface IdentityPreview {
  preview_token: string
  fields: Record<string, {before: string; after: string}>
  nfo?: string
  remaining_reasons: string[]
  message: string
  backup: boolean
}
export interface IdentityResult extends ManualResult {
  status: string
  backup_id?: string | null
  tmdb_id: string
}
