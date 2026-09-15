-- 为动态日期候选加上中文标签注释，例如 9月15日 今天
--
-- custom_phrase.txt 里的条目文本是 \今天、\本周一 这类转义标记，
-- 由 wanxiang.super_filter 在过滤链末尾展开成 N月j日。
-- 本过滤器必须排在 wanxiang.super_filter 之前：此时候选文本仍是原始标记，
-- 写入 genuine.comment 后，super_filter 换文本时会原样带上该注释。

local M = {}

-- 标记 -> 注释。与 lua/wanxiang/super_filter.lua 的
-- relative_day_tokens / relative_week_tokens 一一对应。
local labels = {
    ["\\大前天"] = "大前天",
    ["\\前天"]   = "前天",
    ["\\昨天"]   = "昨天",
    ["\\今天"]   = "今天",
    ["\\明天"]   = "明天",
    ["\\后天"]   = "后天",
    ["\\大后天"] = "大后天",
    ["\\上周一"] = "上周一",
    ["\\上周二"] = "上周二",
    ["\\上周三"] = "上周三",
    ["\\上周四"] = "上周四",
    ["\\上周五"] = "上周五",
    ["\\上周六"] = "上周六",
    ["\\上周日"] = "上周日",
    ["\\本周一"] = "本周一",
    ["\\本周二"] = "本周二",
    ["\\本周三"] = "本周三",
    ["\\本周四"] = "本周四",
    ["\\本周五"] = "本周五",
    ["\\本周六"] = "本周六",
    ["\\本周日"] = "本周日",
    ["\\下周一"] = "下周一",
    ["\\下周二"] = "下周二",
    ["\\下周三"] = "下周三",
    ["\\下周四"] = "下周四",
    ["\\下周五"] = "下周五",
    ["\\下周六"] = "下周六",
    ["\\下周日"] = "下周日",
}

function M.func(input)
    for cand in input:iter() do
        -- 绝大多数候选不以 \ 开头，先做一次单字节判断再查表
        if cand.text:byte(1) == 0x5C then
            local label = labels[cand.text]
            if label then
                cand:get_genuine().comment = label
            end
        end
        yield(cand)
    end
end

return M
