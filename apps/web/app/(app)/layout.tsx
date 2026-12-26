import {Access} from '../access'

/** Everything in here needs a sign-in. The shell stays while the pages change. */
export default function Layout({children}:{children:React.ReactNode}){return <Access>{children}</Access>}
