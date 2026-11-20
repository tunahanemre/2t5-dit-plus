//go:build !darwin

package draghook

// Install: no native drag hook outside macOS (the page falls back to the drop alone).
func Install(fn func(kind string, x, y int, paths []string)) bool { return false }
