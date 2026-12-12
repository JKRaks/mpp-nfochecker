import catalog from './nfo-fields.json'
const labels:Record<string,string>={
  path_id:'目录编号',nfo_id:'NFO 编号',selected:'确认使用的编号',
  manual:'手动保存',remaining_reasons:'仍需处理',previous_result:'上次处理结果',
  actor:'演员',name:'名称',role:'角色',thumb:'图片地址',ratings:'评分',rating:'评分项',value:'数值',votes:'票数',fileinfo:'文件信息',streamdetails:'媒体流',video:'视频流',audio:'音频流',subtitle:'字幕流','@type':'类型','@default':'默认项','@name':'名称',fields:'字段结果',status:'处理状态',message:'说明',error_code:'错误类型',before:'原有内容',text:'输出内容',source_text:'来源原文',source_language:'来源语言',target_language:'目标语言',origin:'内容来源',provider:'翻译服务',model:'模型',usage:'用量',prompt_tokens:'输入 token',completion_tokens:'输出 token',total_tokens:'总 token',cache_hit:'缓存命中',identity:'媒体身份',source_identity:'来源身份',tmdb_id:'TMDB 编号',entity_id:'来源实体编号',kind:'媒体类型',season:'季号',episode:'集号',source_season:'来源季号',source_episode:'来源集号',record_id:'调用记录编号',changed_fields:'变化字段',pending_fields:'待处理字段',provenance:'来源记录',revision:'配置版本',output_hash:'输出摘要',source_hash:'原文摘要',path:'原文件路径',created:'备份时间',committed:'备份已提交',id:'编号',asset:'资产类型',backup_id:'备份编号',version:'文件版本',file_signature:'文件指纹',attempts:'尝试次数',next_retry_at:'下次重试时间',attempted_at:'处理时间',details:'详细结果',local_only_fields:'仅本地字段',rules:'规则',reasons:'原因',expected_ids:'预期来源编号',actual_ids:'实际来源编号',actual_width:'实际宽度',actual_height:'实际高度',min_width:'最低宽度',min_height:'最低高度',server:'服务器',submitted:'已提交刷新',submitted_at:'提交时间',signature:'任务版本',assets:'资产',translation_pending_fields:'翻译待处理字段',request_id:'服务请求编号',billed_characters:'计费字符数',detected_language:'识别语言',retryable:'可重试',nfo:'NFO',results:'处理结果',sync:'Emby 同步',backup:'备份信息'}
export function fieldLabel(key:string){const f=catalog.find(f=>f.value===key);return f?.label || (labels[key]?`${labels[key]}(${key})`:key)}
const errorLabels: Record<string, string> = {
  candidate_rejected: '候选内容未通过检查',
  manual_nfo: '保留手动修改的 NFO',
  source_empty: '刮削来源没有可用内容',
  file_conflict: '文件已变化',
  network: '网络请求失败',
  io: '文件读写失败',
  internal: '处理出错',
  translation_conflict: '翻译规则冲突',
  translation_pending: '等待翻译',
  needs_recheck: '需要重新巡检',
}
const values:Record<string,string>={unimproved:'未改善',pending:'待处理',resolved:'已解决',paused:'已暂停',submitted:'已提交',translated:'翻译完成',official:'采用正式译文',converted:'繁简转换',kept:'保留已有内容',not_applicable:'不适用',protected:'保护本地修改',language_unknown:'语言待确认',no_source_text:'没有可用原文',failed:'失败',complete:'完成',partial:'部分完成',repaired:'已修复',unchanged:'未变化',verified:'已验证',unconfirmed:'未确认',manual:'待人工处理',cooldown:'等待重试',movie:'电影',tv:'整剧',season:'季',episode:'单集',poster:'主图',outline:'简短摘要',plot:'剧情简介',title:'标题',tagline:'宣传语'}
export function displayValue(value:unknown,key=''){if(value===null||value===undefined||value==='')return '（空）';if(typeof value==='boolean')return value?'是':'否';if(typeof value==='number'&&['created','next_retry_at','attempted_at','submitted_at'].includes(key))return value?new Date(value*1000).toLocaleString():'未设置';if(typeof value==='string'&&key==='error_code')return errorLabels[value]||value;return typeof value==='string'&&['status','origin','kind','asset'].includes(key)?values[value]||value:String(value)}
export {catalog}
