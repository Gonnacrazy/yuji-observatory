import { startQrConnect } from '@tencent-connect/qqbot-connector'
const emit = value => process.stdout.write('YUJI:' + JSON.stringify(value) + '\n')
const dispose = startQrConnect({
  onQrDisplayed(url) { emit({ type: 'qr', url }) },
  onSuccess(credentials) { emit({ type: 'credentials', credentials }); setTimeout(() => process.exit(0), 100) },
  onFailure() { emit({ type: 'error', message: 'QQ 绑定失败或超时，请重新扫码' }); process.exit(1) },
}, { displayQrCodeToConsole: false, source: 'yuji' })
setTimeout(() => { dispose(); process.exit(1) }, 300000)
process.on('SIGTERM', () => { dispose(); process.exit(0) })
