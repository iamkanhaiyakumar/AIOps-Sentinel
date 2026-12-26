export const THEME='sentinel-theme'

/** Runs before the first paint, so that a light page never flashes dark. */
export const applyTheme=`try{if(localStorage.getItem('${THEME}')==='light')document.documentElement.dataset.theme='light'}catch{}`
