import type { DataPolicy } from '@bondbuddy/contracts';

// #6 product copy. Every number comes from GET /api/v1/data-policy (server config shared with the purge
// jobs); an unconfigured window is stated as unconfigured, never guessed. Never claim browser-only storage.
// Product policy explicitly confirmed by the user on 2026-12-15.
export const MODEL_TRAINING_NOTICE = '你的材料和数据不会用于大模型训练。';

export const PROJECT_PROCESSING_NOTICE = '你选择上传的资料用于项目保存、内容解析和你发起的任务。为支持这些功能，资料会上传至平台，在按账号隔离的私有存储中保存并处理；上传不等于公开，也不会默认加入共享参考库。使用 AI 功能时，完成任务所需的内容会发送至平台配置的模型服务商处理。';

const window = (value: number | null, unit: string, unset: string) => value === null ? unset : `${value} ${unit}`;

export function dataPolicyCopy(policy: DataPolicy) {
  const purge = policy.purge_enabled
    ? `删除后立即无法访问，原件以及解析证据、OCR 结果、Word 成果和提示词快照等衍生内容会在 ${window(policy.deleted_content_purge_days, '天', '')}内从平台存储中清理`
    : '删除后立即无法访问；自动清理时限尚未配置，配置后会在这里显示';
  const backup = policy.backup_retention_days === null
    ? '备份保留期尚未配置，配置前不对备份删除时限作出承诺。'
    : `平台备份最长保留 ${policy.backup_retention_days} 天，过期自动删除；从备份恢复时会重新执行删除记录，已删除的内容不会重新出现。`;
  return {
    processing: `注册及验证手机号时，平台收集手机号用于验证号码控制权、防止重复领取新用户权益和忘记密码时重置密码，发送验证码时会将手机号及短信内容交给腾讯云短信服务处理。密码仅保存为不可逆哈希，验证码不在页面回显。${MODEL_TRAINING_NOTICE}${PROJECT_PROCESSING_NOTICE}`,
    retention: `为便于继续处理项目，材料、解析结果和成果在你删除材料、删除项目或注销账号前予以保存。未完成保存的临时上传${window(policy.orphan_upload_purge_hours, '小时', '（清理时限尚未配置）')}后清理。任务处理记录（包括发送给模型的内容和模型回复）最长保留 ${policy.log_content_retention_days} 天。`,
    deletion: `在项目页的“项目材料”中点“删除”可删除单份材料；点页面右上方的“删除项目”可删除整个项目及其全部材料和成果；在“账号设置”中可注销账号。${purge}。仍在执行中的任务正在读取的材料，会在任务结束后再清理；有任务执行时不能删除项目。为了审计和费用核对，平台会保留文件哈希与大小、任务状态、模型调用次数与用量等不含文件内容的记录。为防止注销后重复注册领取权益，注销后仍保留已验证手机号的占用和必要注册记录，该号码不能换账号重复绑定。你已下载到本机的文件不受平台删除影响。`,
    backup
  };
}
