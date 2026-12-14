--[[
predict_dismiss: 光标离开时收起上屏联想菜单

librime-predict 的 predictor 只在 BackSpace / Escape 时清除联想，
其余按键（方向键、Home/End、Cmd/Ctrl/Option 组合键等）会穿透到应用、移动光标，
联想菜单却还留着，选词后插到新光标处，与触发联想的词脱节。

不能直接 ctx:clear()：predictor 监听 context 更新，组合为空时会按上一次上屏立即重新联想。
只有它自己处理 Escape 时会标记 kDelete 抑制重联想，所以这里补发一个 Escape 给引擎，
再返回 kNoop 让原按键照常传给应用。Up/Down/PageUp/PageDown 留给菜单翻选。

须放在 engine/processors 中 predictor 之前。
--]]

local kNoop = 2

-- 移动光标或交给应用处理的按键
local dismiss_keys = {
  Left = true, Right = true, Home = true, End = true,
  KP_Left = true, KP_Right = true, KP_Home = true, KP_End = true,
  Return = true, KP_Enter = true, Tab = true, ISO_Left_Tab = true,
}

local function is_predicting(ctx)
  local comp = ctx.composition
  if comp:empty() then return false end
  return comp:back():has_tag("prediction")
end

local function processor(key, env)
  if key:release() then return kNoop end
  local ctx = env.engine.context
  if ctx.input ~= "" or not is_predicting(ctx) then return kNoop end

  local name = key:repr():match("[^+]+$")
  if dismiss_keys[name] or key:ctrl() or key:alt() or key:super() then
    env.engine:process_key(KeyEvent("Escape"))
  end
  return kNoop
end

return processor
