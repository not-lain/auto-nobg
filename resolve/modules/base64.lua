-- Standard-alphabet base64 with padding, in plain Lua (no bit library).
local CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"

local function char_at(n)
    return CHARS:sub(n + 1, n + 1)
end

return function(data)
    local out = {}
    for i = 1, #data, 3 do
        local a, b, c = data:byte(i, i + 2)
        local n = a * 65536 + (b or 0) * 256 + (c or 0)
        out[#out + 1] = char_at(math.floor(n / 262144))
            .. char_at(math.floor(n / 4096) % 64)
            .. (b and char_at(math.floor(n / 64) % 64) or "=")
            .. (c and char_at(n % 64) or "=")
    end
    return table.concat(out)
end
