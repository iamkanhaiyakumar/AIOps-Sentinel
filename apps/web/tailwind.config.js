// Colours come from the tokens in app/style.css, so that both themes use the same classes.
const color=name=>`rgb(var(--${name}) / <alpha-value>)`

module.exports={
 content:['./app/**/*.tsx','./components/**/*.tsx'],
 theme:{extend:{
  colors:{
   background:color('background'),foreground:color('foreground'),
   card:color('card'),border:color('border'),input:color('input'),ring:color('ring'),
   muted:{DEFAULT:color('muted'),foreground:color('muted-foreground')},
   primary:{DEFAULT:color('primary'),foreground:color('primary-foreground')},
   secondary:{DEFAULT:color('secondary'),foreground:color('secondary-foreground')},
   success:color('success'),warning:color('warning'),destructive:color('destructive'),
  },
  borderRadius:{lg:'16px',md:'8px'},
  fontFamily:{
   sans:['system-ui','Segoe UI','Arial','sans-serif'],
   mono:['ui-monospace','Cascadia Mono','Consolas','monospace'],
  },
  fontSize:{meta:['13px','18px']},
 }},
}
