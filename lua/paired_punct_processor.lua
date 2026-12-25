-- 成对符号的标点键：只在紧跟触发键时进入输入串，否则照常当标点上屏。
--
-- 例：paired_symbols/trigger 为 S，symkey 里有 '"': "“|”"，且 " 已加入 speller/alphabet。
--   nihaoS"  -> " 进入输入串，由 wanxiang.super_filter 包裹成「“你好”」
--   nihao"   -> 先上屏当前组合（同按空格），再把 " 交给 punctuator，打出「“」
--
-- 须放在 engine/processors 的 speller 之前。
-- 可选配置：paired_symbols/punct_keys，列出要这样处理的键，默认 `"`。
-- 不要把 ` 放进去：它还是辅码触发键，需要在任何位置进入输入串。

local P = {}

function P.init(env)
    local config = env.engine.schema.config
    env.trigger = config:get_string("paired_symbols/trigger") or "\\"
    env.keys = {}
    local keys = config:get_string("paired_symbols/punct_keys") or '"'
    for i = 1, #keys do
        env.keys[keys:byte(i)] = true
    end
end

function P.func(key, env)
    if key:release() or key:ctrl() or key:alt() or key:super() or not env.keys[key.keycode] then
        return 2
    end
    local ctx = env.engine.context
    if ctx:get_option("ascii_mode") or not ctx:is_composing() then
        return 2
    end
    local input = ctx.input
    if input == "" then
        -- 只有预测菜单（输入串为空）：丢弃预测，不能 commit，否则会上屏首个预测候选
        ctx:clear()
        return 2
    end
    if ctx.caret_pos == #input and #input > #env.trigger and input:sub(-#env.trigger) == env.trigger then
        return 2 -- 紧跟触发键：交给 speller 收进输入串
    end
    -- 其余情况：先上屏，组合清空后 speller 不收（initials 不含该键），punctuator 照常处理
    ctx:commit()
    return 2
end

return P
