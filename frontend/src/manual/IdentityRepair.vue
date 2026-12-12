<script setup lang="ts">
import {computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch} from 'vue'
import type {HostProps} from '../types'
import type {IdentityCandidate, IdentityDetail, IdentityMedia, IdentityMode, IdentityPreview, IdentityResult} from './types'
import DetailReadout from '../detail/DetailReadout.vue'
import {fieldLabel} from '../detail/labels'

const props = defineProps<{
  api: HostProps['api']
  endpoint: (name: string) => string
  labels: Record<string, string>
  runId: string
  dryRun: boolean
  items: {id: string; path: string}[]
  itemId: string
}>()
const emit = defineEmits<{
  (event: 'saved', itemId: string): void
  (event: 'busy', busy: boolean): void
  (event: 'close'): void
}>()
const queue = ref(props.items)
const item = shallowRef(props.items.find(row => row.id === props.itemId)!)
const position = computed(() => queue.value.findIndex(row => row.id === item.value.id))
const nextItem = shallowRef<typeof item.value>()
const filename = computed(() => item.value.path.split(/[/\\]/).filter(Boolean).pop())
const detail = shallowRef<IdentityDetail>()
const candidates = ref<Record<string, IdentityCandidate>>({})
const problems = ref<Record<string, string>>({})
const choice = ref<'' | 'path' | 'nfo' | 'custom'>('')
const custom = ref('')
const valid = computed(() => /^[1-9][0-9]{0,31}$/.test(custom.value))
const id = computed(() => choice.value === 'custom' ? (valid.value ? custom.value : '') :
  choice.value === 'path' ? detail.value?.path_id : choice.value === 'nfo' ? detail.value?.nfo_id : '')
const candidate = computed(() => id.value ? candidates.value[id.value] : undefined)
const keep = computed(() => !!id.value && id.value === detail.value?.nfo_id)
const canReview = computed(() => keep.value ? !detail.value?.confirmed : !!candidate.value?.token)
const more = ref(false)
const showXml = ref(false)
const compareId = ref('')
const mode = ref<IdentityMode>()
const writing = computed(() => mode.value === 'patch' || mode.value === 'replace')
const checked = ref(false)
const preview = shallowRef<IdentityPreview>()
const result = shallowRef<IdentityResult>()
const step = computed(() => result.value ? 2 : mode.value ? 1 : 0)
const error = ref('')
const working = ref('')
const top = ref<HTMLElement>()
let request = new AbortController()
const cards = computed(() => detail.value ? [
  {key: 'path', title: '采用目录编号', id: detail.value.path_id, media: candidates.value[detail.value.path_id]?.media,
    poster: poster(candidates.value[detail.value.path_id]?.media)},
  {key: 'nfo', title: '保留 NFO 编号', id: detail.value.nfo_id, media: detail.value.local,
    poster: poster(candidates.value[detail.value.nfo_id]?.media) || poster(detail.value.local)},
] as const : [])
watch(custom, (_, previous) => {
  if (previous && !cards.value.some(card => card.id === previous)) {
    delete candidates.value[previous]
    delete problems.value[previous]
    if (compareId.value === previous) compareId.value = compareOptions.value[0] || ''
  }
})
const compareOptions = computed(() => {
  const ids = cards.value.map(card => card.id)
  if (valid.value && candidates.value[custom.value] && !ids.includes(custom.value)) ids.push(custom.value)
  return ids.filter(key => candidates.value[key])
})
const comparison = computed(() => {
  const other = candidates.value[compareId.value]?.media
  if (!detail.value || !other) return []
  function fields(media: IdentityMedia) {
    return [media.title, media.originaltitle, media.premiered || media.year, media.tmdb_id, media.ids.imdb, media.plot]
  }
  const local = fields(detail.value.local), source = fields(other)
  return ['片名', '原名', '上映时间', 'TMDB 编号', 'IMDb 编号', '剧情简介'].map((label, i) =>
    ({label, local: local[i], source: source[i]}))
})
function poster(media?: IdentityMedia) {
  return media?.poster?.startsWith('https://image.tmdb.org/') ? media.poster : ''
}
function describe(reason: unknown) {
  const err = reason as {response?: {data?: {detail?: unknown}}; message?: string}
  const info = err?.response?.data?.detail
  return typeof info === 'string' ? info : err?.message || '请求失败，请稍后重试。'
}
function scrollTop() {
  void nextTick(() => { if (top.value?.parentElement) top.value.parentElement.scrollTop = 0 })
}
const params = computed(() => ({run_id: props.runId, item_id: item.value.id}))
onMounted(() => load(item.value))
onBeforeUnmount(() => request.abort())

async function load(row: typeof item.value) {
  request.abort()
  request = new AbortController()
  const {signal} = request
  item.value = row
  detail.value = preview.value = result.value = mode.value = undefined
  error.value = choice.value = custom.value = compareId.value = ''
  more.value = showXml.value = checked.value = false
  candidates.value = {}
  problems.value = {}
  working.value = 'loading'
  scrollTop()
  try {
    const data = await props.api.get<IdentityDetail>(props.endpoint('identity_detail'), {params: params.value, signal})
    if (signal.aborted) return
    detail.value = data
    // MoviePilot 的候选读取共用同一把锁，按顺序读取，单个失败不影响另一项。
    await lookup(data.path_id)
    if (!signal.aborted) await lookup(data.nfo_id)
  } catch (reason) {
    if (!signal.aborted) error.value = describe(reason)
  } finally {
    if (!signal.aborted) working.value = ''
  }
}
async function lookup(tmdb_id: string) {
  if (!detail.value || !tmdb_id) return
  const {signal} = request
  const relevant = () => !signal.aborted && (custom.value === tmdb_id || cards.value.some(card => card.id === tmdb_id))
  working.value = tmdb_id
  delete problems.value[tmdb_id]
  try {
    const data = await props.api.post<IdentityCandidate>(props.endpoint('identity_candidate'),
      {...params.value, version: detail.value.version, tmdb_id}, {signal, timeout: 120_000})
    if (!relevant()) return
    if (data.media.tmdb_id !== tmdb_id) throw new Error('返回的 TMDB 编号不一致，请重新读取。')
    candidates.value[tmdb_id] = data
    if (!compareId.value || id.value === tmdb_id) compareId.value = tmdb_id
  } catch (reason) {
    if (relevant()) problems.value[tmdb_id] = describe(reason)
  } finally {
    if (!signal.aborted) working.value = ''
  }
}

function back() {
  error.value = ''
  mode.value = preview.value = undefined
  checked.value = false
  scrollTop()
}
function change(action: IdentityMode) {
  return {...params.value, version: detail.value!.version, mode: action,
    tmdb_id: action === 'revoke' ? detail.value!.nfo_id : id.value,
    ...(action === 'patch' || action === 'replace' ? {token: candidate.value?.token} : {})}
}
async function review(action: IdentityMode) {
  if (!detail.value || working.value || (action === 'revoke' ? !detail.value.confirmed : !canReview.value)) return
  if (action === 'patch' && !candidate.value?.can_patch) return
  const {signal} = request
  error.value = ''
  working.value = 'preview'
  checked.value = false
  preview.value = undefined
  mode.value = action
  scrollTop()
  try {
    const data = await props.api.post<IdentityPreview>(props.endpoint('identity_preview'), change(action), {signal, timeout: 120_000})
    if (!signal.aborted) preview.value = data
  } catch (reason) {
    if (!signal.aborted) error.value = describe(reason)
  } finally {
    if (!signal.aborted) working.value = ''
  }
}
async function save() {
  if (!mode.value || !preview.value?.preview_token || working.value || result.value || (writing.value && !checked.value)) return
  const body = {...change(mode.value), preview_token: preview.value.preview_token, confirmed: true}
  error.value = ''
  working.value = 'saving'
  emit('busy', true)
  try {
    result.value = await props.api.post<IdentityResult>(props.endpoint('identity_save'), body, {timeout: 120_000})
    const index = position.value
    queue.value = queue.value.filter(row => row.id !== item.value.id)
    nextItem.value = queue.value[index] || queue.value[0]
    emit('saved', item.value.id)
  } catch (reason) {
    error.value = describe(reason)
    checked.value = false
    preview.value = undefined
  } finally {
    working.value = ''
    emit('busy', false)
    scrollTop()
  }
}
</script>

<template>
  <div ref="top" class="identity-editor">
    <template v-if="showXml && detail">
      <DetailReadout :data="{nfo: detail.nfo}" :path="detail.path"/>
      <footer><button type="button" @click="showXml=false; scrollTop()">返回核对身份</button></footer>
    </template>
    <template v-else>
      <div class="stage">
        <ol aria-label="处理进度">
          <li v-for="(label,i) in ['核对身份','预览修改','复查结果']" :key="label" :aria-current="step===i ? 'step' : undefined">
            <b>{{i < step ? '✓' : i+1}}</b>{{label}}
          </li>
        </ol>
        <div class="info">
          <span class="filename" :title="item.path">
            <svg viewBox="0 0 24 24"><path d="M5 2h9l5 5v15H5zM14 2v5h5M10 11l5 3-5 3z"/></svg>
            {{filename}}
          </span>
          <span v-if="step === 0" class="tag" :class="{warn: !detail?.confirmed}">{{detail?.confirmed ? '已确认 NFO 编号' : 'TMDB 编号冲突'}}</span>
          <nav v-if="!step && queue.length > 1" aria-label="本页媒体身份冲突">
            <button type="button" class="link" aria-label="上一条" :disabled="position===0" @click="load(queue[position-1])">
              <svg viewBox="0 0 24 24"><path d="m15 6-6 6 6 6"/></svg>
            </button>
            <span>{{position+1}} / {{queue.length}}</span>
            <button type="button" class="link" aria-label="下一条" :disabled="position===queue.length-1" @click="load(queue[position+1])">
              <svg viewBox="0 0 24 24"><path d="m9 6 6 6-6 6"/></svg>
            </button>
          </nav>
        </div>
        <p v-if="error" class="note warn" role="alert">{{error}}</p>
        <p v-if="working==='loading'" role="status">正在读取本地 NFO…</p>

        <template v-if="result">
          <div class="receipt" role="status">
            <span>✓</span>
            <h3>{{result.message}}</h3>
            <small v-if="mode!=='revoke'">TMDB {{result.tmdb_id}}</small>
          </div>
          <dl>
            <div><dt>本地复查</dt><dd>{{labels[result.status] || result.status}}</dd></div>
            <div><dt>备份</dt><dd>{{result.backup_id ? '已保留原 NFO' : result.changed ? '未创建备份' : '文件未变更，无需备份'}}</dd></div>
            <div><dt>Emby 联动</dt><dd>
              <span v-if="!result.changed">无需刷新</span>
              <span v-else-if="mode==='patch'">仅修正本地编号，未提交刷新</span>
              <span v-else-if="!result.sync.length">{{detail?.emby_mode === 'off' ? '联动已关闭' : '本次未提交刷新'}}</span>
              <template v-else>
                <p v-for="sync in result.sync" :key="sync.server">{{sync.server}} · {{labels[sync.status] || sync.status}} {{sync.message}}</p>
                <small>后续同步进度可在巡检结果中查看。</small>
              </template>
            </dd></div>
          </dl>
          <p v-if="result.remaining_reasons.length" class="note warn">仍需处理：{{result.remaining_reasons.join('；')}}</p>
          <p v-if="queue.length" class="note">本页还有 {{queue.length}} 条媒体身份冲突待处理。</p>
        </template>

        <template v-else-if="detail && mode">
          <div v-if="writing" class="pair" role="radiogroup" aria-label="修改方式">
            <label class="card option">
              <input type="radio" name="identity-mode" :checked="mode==='replace'" :disabled="!!working" @change="review('replace')">
              重新生成 NFO
            </label>
            <label class="card option">
              <input type="radio" name="identity-mode" :checked="mode==='patch'" :disabled="!!working || !candidate?.can_patch" @change="review('patch')">
              仅修正编号
            </label>
          </div>
          <p v-if="writing && !candidate?.can_patch" class="note warn">{{candidate?.patch_reason || '无法单独修正编号，请核对整份 NFO。'}}</p>
          <p v-if="working==='preview'" role="status">正在复查修改…</p>
          <template v-if="preview">
            <p v-if="preview.message" class="note" :class="{warn: mode==='replace'}">
              {{preview.message}}<template v-if="mode==='replace'"> 手填文字可能被覆盖。图片和媒体文件保持原样。</template>
            </p>
            <template v-if="writing">
              <table v-if="Object.keys(preview.fields).length" aria-label="保存前后对比">
                <thead><tr><th>字段</th><th>当前内容</th><th>保存后</th></tr></thead>
                <tbody><tr v-for="(diff,key) in preview.fields" :key="key">
                  <th scope="row">{{fieldLabel(key)}}</th><td>{{diff.before || '（空）'}}</td>
                  <td :class="{changed: diff.before !== diff.after}">{{diff.after || '（空）'}}</td>
                </tr></tbody>
              </table>
              <details v-if="preview.nfo"><summary>查看待写入的 XML</summary><pre>{{preview.nfo}}</pre></details>
            </template>
            <dl v-else>
              <div><dt>NFO 编号</dt><dd>TMDB {{detail.nfo_id}}</dd></div>
              <div><dt>目录标记</dt><dd>TMDB {{detail.path_id}}</dd></div>
              <div><dt>写入范围</dt><dd>{{mode==='keep' ? '只记录本次身份确认' : '撤销确认，重新标记编号冲突'}}</dd></div>
              <div><dt>Emby</dt><dd>无需刷新</dd></div>
            </dl>
            <p v-if="preview.remaining_reasons.length" class="note warn">保存后仍需处理：{{preview.remaining_reasons.join('；')}}</p>
            <p v-if="dryRun" class="note warn">当前记录来自试运行。确认后会实际{{writing ? '写入 NFO' : '更新身份确认记录'}}。</p>
            <label v-if="writing" class="confirm"><input v-model="checked" type="checkbox" :disabled="!!working">我已核对媒体身份，确认使用 TMDB {{id}}</label>
          </template>
        </template>

        <template v-else-if="detail">
          <div class="pair">
            <div v-for="card in cards" :key="card.key" class="card">
              <label>
                <span class="option">
                  <input type="radio" name="identity" :value="card.key" v-model="choice" :aria-label="card.title"
                         @change="compareId=candidates[card.id] ? card.id : compareId">
                  {{card.title}}
                  <svg viewBox="0 0 24 24">
                    <path v-if="card.key==='path'" d="M2 19V4h7l2 3h9v4M2 19l3-8h17l-3 8z"/>
                    <path v-else d="M5 2h9l5 5v15H5zM14 2v5h5M9 12h6M9 16h6"/>
                  </svg>
                </span>
                <span class="portrait">
                  <span class="poster" aria-hidden="true">
                    <svg viewBox="0 0 24 24"><rect x="3" y="3" width="18" height="18" rx="3"/><path d="M7 3v18M17 3v18M3 8h4m10 0h4M3 16h4m10 0h4M7 12h10"/></svg>
                    <img v-if="card.poster" :key="card.poster" :src="card.poster"
                         alt="" referrerpolicy="no-referrer" @error="($event.target as HTMLImageElement).hidden=true">
                  </span>
                  <span class="media">
                    <strong>{{card.media?.title || card.media?.originaltitle || (card.key==='nfo' ? '未填写片名' : problems[card.id] ? '未能读取候选' : '正在读取候选…')}}</strong>
                    <small>{{card.key==='path' ? '目录候选' : '本地 NFO'}} {{card.media?.premiered || card.media?.year}}</small>
                    <b><span>TMDB</span> {{card.id}}</b>
                    <small v-if="card.media?.originaltitle && card.media.title !== card.media.originaltitle">原名 {{card.media.originaltitle}}</small>
                    <small v-if="card.media?.ids.imdb">IMDb {{card.media.ids.imdb}}</small>
                    <small v-if="card.key==='nfo' && candidates[card.id]">编号候选 {{candidates[card.id].media.title}} {{candidates[card.id].media.year}}</small>
                    <small v-if="card.key==='nfo' && working===card.id" role="status">正在读取候选…</small>
                  </span>
                </span>
              </label>
              <p v-if="problems[card.id]" class="note warn">
                {{problems[card.id]}}
                <button class="link" type="button" :disabled="!!working" @click="lookup(card.id)">重新读取候选</button>
              </p>
            </div>
          </div>
          <div class="tools">
            <button type="button" class="link" :aria-expanded="more" @click="more=!more">
              <svg viewBox="0 0 24 24"><path :d="more ? 'm6 15 6-6 6 6' : 'm6 9 6 6 6-6'"/></svg>
              {{more ? '收起对比' : '更多字段对比'}}
            </button>
            <button class="link" type="button" @click="showXml=true; scrollTop()">
              <svg viewBox="0 0 24 24"><path d="M5 2h9l5 5v15H5zM14 2v5h5M9 12h6M9 16h6"/></svg>
              查看 NFO
            </button>
          </div>
          <template v-if="more">
            <div class="compare">
              <button v-for="key in compareOptions" :key="key" type="button" :aria-pressed="key===compareId" @click="compareId=key">
                {{key===detail.path_id ? '目录' : key===detail.nfo_id ? 'NFO' : '自选'}}编号 {{key}}
              </button>
            </div>
            <table v-if="comparison.length" aria-label="媒体资料对比">
              <thead><tr><th>对比字段</th><th>编号候选</th><th>现有 NFO</th></tr></thead>
              <tbody><tr v-for="row in comparison" :key="row.label">
                <th scope="row">{{row.label}}</th><td>{{row.source || '暂无资料'}}</td><td>{{row.local || '未填写'}}</td>
              </tr></tbody>
            </table>
            <p v-else class="note">{{working ? '正在读取候选…' : '没有可对比的候选。仍可查看本地 NFO。'}}</p>
          </template>
          <div class="card">
            <label class="option">
              <input type="radio" name="identity" value="custom" v-model="choice">
              指定其他 TMDB 编号
              <svg viewBox="0 0 24 24"><circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/></svg>
            </label>
            <div v-if="choice==='custom'" class="custom">
              <div>
                <input v-model.trim="custom" type="text" aria-label="输入 TMDB 编号" placeholder="输入 TMDB 编号"
                       inputmode="numeric" spellcheck="false" autocomplete="off" :aria-invalid="!!custom && !valid">
                <button type="button" :disabled="!!working || !valid || !!candidate" @click="lookup(custom)">{{working===custom && custom ? '正在读取…' : '读取候选'}}</button>
              </div>
              <p v-if="custom && !valid" role="alert">请输入 1 至 32 位正整数，首位不能是 0。</p>
              <p v-else-if="valid && problems[custom]" role="alert">{{problems[custom]}}</p>
              <p v-if="candidate" class="note" role="status">{{candidate.media.title}} {{candidate.media.year}} · TMDB {{candidate.media.tmdb_id}}</p>
            </div>
          </div>
          <p v-if="keep" class="note">{{detail.confirmed ? '已确认使用本地 NFO 编号。可撤销确认，或选择其他编号。' : '保留本地 NFO，只记录这次确认。目录或编号变化后会再次核对。'}}</p>
          <p v-else-if="candidate?.patch_reason && !candidate.can_patch" class="note warn">{{candidate.patch_reason}}</p>
        </template>
      </div>
      <footer>
        <template v-if="result">
          <button type="button" @click="emit('close')">返回巡检结果</button>
          <button v-if="nextItem" type="button" class="action" @click="load(nextItem)">处理下一条</button>
        </template>
        <template v-else-if="mode">
          <small v-if="preview" :class="{warn: writing && !preview.backup}">{{!writing ? '不改动媒体文件' : preview.backup ? 'NFO 备份已开启' : '本次不备份 NFO'}}</small>
          <button type="button" :disabled="!!working" @click="back">上一步</button>
          <button v-if="error" type="button" @click="load(item)">重新读取</button>
          <button v-else type="button" class="action" :disabled="!!working || !preview || (writing && !checked)" @click="save">
            {{working==='saving' ? '正在保存并复查…' : mode==='keep' ? '确认保留' : mode==='revoke' ? '确认撤销' : preview?.backup ? '备份并保存' : '保存 NFO'}}
          </button>
        </template>
        <template v-else>
          <button v-if="detail?.confirmed" type="button" class="link" :disabled="!!working" @click="review('revoke')">撤销确认</button>
          <button v-else type="button" class="link" @click="emit('close')">← 巡检结果</button>
          <button type="button" @click="emit('close')">取消</button>
          <button v-if="error" type="button" @click="load(item)">重新读取</button>
          <button v-else type="button" class="action" :disabled="!!working || !canReview" @click="review(keep ? 'keep' : 'replace')">
            预览修改<svg viewBox="0 0 24 24"><path d="M4 12h16m-6-6 6 6-6 6"/></svg>
          </button>
        </template>
      </footer>
    </template>
  </div>
</template>

<style scoped>
.identity-editor {
  --surface: rgb(var(--v-theme-surface, 255, 255, 255));
  --on-primary: rgb(var(--v-theme-on-primary, 255, 255, 255));
  --chosen: rgba(var(--v-theme-primary, 82, 105, 205), .08);
  --pad: clamp(14px, 3vw, 22px);
  color: inherit; font-size: 14px; line-height: 1.55; overflow-wrap: anywhere;
}
.identity-editor * {box-sizing: border-box}
.stage {display: grid; grid-template-columns: minmax(0, 1fr); gap: 15px; padding: 18px var(--pad)}
p, h3, ol, pre, dl, dd {margin: 0}
small, nav, dl, table, .note, .confirm, summary {font-size: 13px}
small, dt, nav, th[scope=row] {color: var(--muted)}
svg {width: 17px; height: 17px; flex: none; fill: none; stroke: currentColor; stroke-width: 1.7; stroke-linejoin: round; stroke-linecap: round}
input, button {font: inherit; color: inherit}
button, .custom input {min-width: 0; border: 1px solid var(--line); background: var(--surface); border-radius: 8px; padding: 8px 12px}
button, label, summary, input[type=radio], input[type=checkbox] {cursor: pointer}
input[type=radio], input[type=checkbox] {margin: 0; appearance: auto; accent-color: var(--accent); width: 17px; height: 17px; flex: none}
button:disabled, .option:has(input:disabled) {opacity: .5; cursor: default}
:is(input, button, summary):focus-visible {outline: 2px solid var(--accent); outline-offset: 3px}
button, .info, .filename, nav, .option, .tools, .compare, .custom > div, footer, .confirm, ol, li {display: flex; align-items: center; gap: 8px}
button {justify-content: center; gap: 6px; line-height: 1.5}
button.link {background: transparent; color: var(--accent); border-color: transparent; padding-inline: 5px; font-size: 13px}
button.action {background: var(--accent); border-color: var(--accent); color: var(--on-primary); font-weight: 500}
ol {list-style: none; padding: 0; gap: 10px; font-size: 13px; color: var(--muted)}
li {gap: 7px; flex: none}
li + li {flex: 1; white-space: nowrap}
li + li::before {content: ''; height: 1px; background: var(--line); flex: 1; margin-inline-end: 4px}
li b {display: grid; place-items: center; width: 23px; height: 23px; font-weight: 500; font-size: 12px; border-radius: 50%; background: var(--tint); border: 1px solid var(--line)}
li[aria-current] {color: var(--accent); font-weight: 600}
li[aria-current] b {background: var(--accent); border-color: var(--accent); color: var(--on-primary)}
.info, .compare, footer {flex-wrap: wrap}
.filename {flex: 1; font-weight: 500}
.filename svg, .option svg {color: var(--muted)}
.tag {font-size: 12px; border-radius: 6px; padding: 4px 8px; background: var(--tint)}
nav {gap: 2px; font-variant-numeric: tabular-nums}
nav .link {color: inherit; width: 34px}
.pair {display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 13px}
.card {border: 1px solid var(--line); border-radius: 11px; min-width: 0}
@media(hover: hover) {
  button:hover:not(:disabled, .action), .card:hover:not(:has(input:disabled, input:checked)) {background: var(--tint)}
}
.card:has(input:checked), button[aria-pressed=true] {border-color: var(--accent); background: var(--chosen); box-shadow: inset 0 0 0 .5px var(--accent)}
.option {font-weight: 500; padding: 12px 14px; gap: 9px}
.option svg {margin-inline-start: auto}
.portrait {display: grid; grid-template-columns: clamp(76px, 13vw, 106px) minmax(0, 1fr); padding: 0 14px 14px; align-items: center; gap: 14px}
.poster {position: relative; aspect-ratio: 2/3; display: grid; place-items: center; background: var(--tint); border-radius: 6px; overflow: hidden}
.poster svg {width: 30%; height: auto; color: var(--line)}
.poster img {position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover}
.media {display: grid; gap: 3px; line-height: 1.4}
.media strong, h3 {font-size: 17px; font-weight: 600}
.media b {font-size: 16px; font-weight: 600; margin-block: 5px 3px; font-variant-numeric: tabular-nums}
.media b span {font-size: 11px; font-weight: 500; color: var(--muted); background: var(--tint); border-radius: 4px; border: 1px solid var(--line); padding: 2px 4px; vertical-align: 2px; margin-inline-end: 2px}
.tools {justify-content: space-between; margin-block: -9px}
.custom {padding: 0 14px 14px; display: grid; gap: 10px}
.custom input {flex: 1; font-size: 16px}
.note {border-radius: 8px; padding: 10px 13px; background: var(--tint)}
.warn {background: #ec961521; color: color-mix(in srgb, rgb(var(--v-theme-on-surface, 43, 48, 58)) 40%, #e38310)}
table {border-spacing: 0; width: 100%; table-layout: fixed; text-align: start; border: 1px solid var(--line); border-radius: 9px; overflow: hidden}
th, td {text-align: start; padding: 9px 12px; font-weight: 400; vertical-align: top; white-space: pre-wrap}
thead th {background: var(--tint); font-weight: 500}
tbody th, td, dl > div + div {border-top: 1px solid var(--line)}
.changed {color: var(--accent); background: var(--chosen)}
summary {color: var(--accent); padding: 6px 0}
pre {max-height: 16rem; font: 13px/1.6 monospace; overflow: auto; white-space: pre-wrap; padding: 12px; background: var(--tint); border-radius: 8px}
.confirm {align-items: start}
.confirm input {margin-top: 2px}
.receipt {display: grid; gap: 7px; justify-items: center; text-align: center}
.receipt span {display: grid; place-items: center; width: 46px; height: 46px; font-size: 24px; border-radius: 50%; color: rgb(var(--v-theme-success, 24, 116, 83)); background: rgba(var(--v-theme-success, 24, 116, 83), .1)}
dl {border: 1px solid var(--line); border-radius: 9px; padding: 0 15px}
dl > div {display: flex; gap: 14px; justify-content: space-between; padding: 11px 0}
dt {flex: none}
dd {text-align: end}
footer {justify-content: flex-end; position: sticky; bottom: 0; padding: 12px var(--pad); border-top: 1px solid var(--line); background: var(--surface)}
footer small, footer .link {margin-inline-end: auto}
@media(max-width: 700px) {
  .identity-editor {display: flex; flex-direction: column; min-height: 100%}
  footer {margin-block-start: auto}
  .stage {gap: 12px; padding-block: 14px}
  ol, li {gap: 5px; font-size: 12px}
  li + li::before {margin: 0}
  li b {width: 20px; height: 20px}
  button {min-height: 42px; padding-inline: 10px}
  .pair {grid-template-columns: minmax(0,1fr); gap: 10px}
  .portrait {grid-template-columns: 72px minmax(0,1fr); gap: 12px}
  .filename {flex-basis: 100%}
  nav {margin-inline-start: auto}
  .option {padding-block: 11px}
  .media small, footer small {font-size: 12px}
  table, thead, tbody {display: block}
  tr {display: grid; grid-template-columns: repeat(2, minmax(0,1fr))}
  th, td {padding: 7px 10px}
  thead th:first-child {display: none}
  tbody th {grid-column: 1 / -1; padding-bottom: 0; font-size: 12px}
  td {border-top: 0}
}
@media(max-width: 700px) and (max-height: 690px) {
  .stage {padding-block: 10px; gap: 8px}
  .portrait {grid-template-columns: 56px minmax(0,1fr); padding-bottom: 8px}
  .media {gap: 0}
  .media b {margin-block: 2px}
  .option {padding-block: 8px}
  .info {gap: 3px}
}
</style>
