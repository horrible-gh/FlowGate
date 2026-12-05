// F148-5: the Projects whose root the Designer's Project Explorer shows folded. Their tree is not read and their tree
// events are not followed until the root is opened again.
import { reactive } from 'vue'

export const foldedProjectRoots = reactive(new Set<string>())
