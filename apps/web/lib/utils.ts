import {clsx,type ClassValue} from 'clsx'
import {extendTailwindMerge} from 'tailwind-merge'

// `text-meta` is a size of this project. Without this it would be taken for a colour.
const merge=extendTailwindMerge({extend:{classGroups:{'font-size':['text-meta']}}})

/** Joins class names. Later ones replace earlier ones of the same kind. */
export const cn=(...classes:ClassValue[])=>merge(clsx(classes))
