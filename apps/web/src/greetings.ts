export function timeGreeting(date: Date = new Date()): string {
  const hour = date.getHours();
  if (hour >= 5 && hour < 9) return '早上好';
  if (hour >= 9 && hour < 11) return '上午好';
  if (hour >= 11 && hour < 13) return '中午好';
  if (hour >= 13 && hour < 18) return '下午好';
  if (hour >= 18 && hour < 23) return '晚上好';
  return '夜深了';
}

export function greetingPool(name = '', date: Date = new Date()): string[] {
  const clean = name.trim();
  const tod = timeGreeting(date);
  if (!clean) {
    return [
      '有什么可以帮你？',
      '今天想问什么？',
      '今天想探索什么？',
      '想从哪里开始？',
      '有什么好奇的事吗？',
      `${tod}，想聊点什么？`,
      `${tod}，随时为你效劳。`,
    ];
  }
  return [
    `今天想问什么，${clean}？`,
    `${clean}，今天想问什么？`,
    `你好，${clean}。`,
    `${tod}，${clean}。`,
    `今天想问什么？${clean}。`,
    `今天想探索什么，${clean}？`,
    `有什么可以帮你，${clean}？`,
  ];
}

export function pickGreeting(name = '', seed = 0, date: Date = new Date()): string {
  const pool = greetingPool(name, date);
  const index = ((Math.trunc(seed) % pool.length) + pool.length) % pool.length;
  return pool[index];
}
