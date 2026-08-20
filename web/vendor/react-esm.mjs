// Single-React ESM shim: re-export the window.React loaded by the UMD tag,
// so lucide-react never gets a second React instance.
const R = window.React;
export default R;
export const useState = R.useState;
export const useEffect = R.useEffect;
export const useRef = R.useRef;
export const useCallback = R.useCallback;
export const useMemo = R.useMemo;
export const useContext = R.useContext;
export const useReducer = R.useReducer;
export const useLayoutEffect = R.useLayoutEffect;
export const createContext = R.createContext;
export const createElement = R.createElement;
export const Fragment = R.Fragment;
export const forwardRef = R.forwardRef;
export const memo = R.memo;
export const Children = R.Children;
