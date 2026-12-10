export const eventThemes: Record<string, string> = {
  社会热点: '#ff679f',
  消费民生: '#b7ed65',
  公共服务: '#52e3fa',
  科技产业: '#b297ff',
  经济观察: '#ff9964',
  综合资讯: '#789cff',
}

export const themeColor = (theme: string) => eventThemes[theme] ?? eventThemes.综合资讯
