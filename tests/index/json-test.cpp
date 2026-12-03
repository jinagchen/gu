#include "../../src/index/json.hpp"

#include <clocale>
#include <cmath>
#include <iostream>
#include <limits>

namespace {

using namespace agent_io::index_json;

int failures = 0;

void Require(bool condition, std::string_view message) {
    if (!condition) {
        ++failures;
        std::cerr << "FAIL: " << message << '\n';
    }
}

struct RestoreNumericLocale {
    std::string name;
    ~RestoreNumericLocale() {
        Require(std::setlocale(LC_NUMERIC, name.c_str()) != nullptr, "restore LC_NUMERIC");
    }
};

bool UseCommaDecimal() {
    for (const char* locale : {"de-DE", "German_Germany.1252", "fr-FR", "French_France.1252"}) {
        if (std::setlocale(LC_NUMERIC, locale) &&
            std::string_view(std::localeconv()->decimal_point) == ",")
            return true;
    }
    return false;
}

std::string CheckNumbers() {
    using Double = std::numeric_limits<double>;
    constexpr auto signed_min = (std::numeric_limits<std::int64_t>::min)();
    constexpr auto unsigned_max = (std::numeric_limits<std::uint64_t>::max)();

    const auto minimum = Parse("-9223372036854775808");
    Require(minimum.ok && minimum.value.IsInteger() && minimum.value.Negative() &&
                minimum.value.Magnitude() == (std::uint64_t{1} << 63) &&
                Write(minimum.value) == "-9223372036854775808", "parse and write INT64_MIN");
    const auto maximum = Parse("18446744073709551615");
    Require(maximum.ok && maximum.value.IsInteger() && !maximum.value.Negative() &&
                maximum.value.Magnitude() == unsigned_max &&
                Write(maximum.value) == "18446744073709551615", "parse and write UINT64_MAX");
    const auto signed_max_plus_one = Parse("9223372036854775808");
    Require(signed_max_plus_one.ok && signed_max_plus_one.value.IsInteger() &&
                !signed_max_plus_one.value.Negative() &&
                signed_max_plus_one.value.Magnitude() == (std::uint64_t{1} << 63),
            "positive integer uses the unsigned range");
    const auto integer_zero = Parse("-0");
    Require(integer_zero.ok && integer_zero.value.IsInteger() &&
                Write(integer_zero.value) == "0", "integer -0 keeps canonical zero");

    const auto fraction = Parse("1.5");
    Require(fraction.ok && fraction.value.IsReal() && fraction.value.AsReal() == 1.5,
            "parse a decimal point under the active locale");
    const auto exponent = Parse("-1.25E+2");
    Require(exponent.ok && exponent.value.IsReal() && exponent.value.AsReal() == -125.0,
            "parse a fraction with an exponent");
    Require(Write(Value::Real(1.5)) == "1.5" && Write(Value::Real(2.0)) == "2.0",
            "serialize a decimal point and preserve the real kind");

    for (const char* invalid : {"-9223372036854775809", "18446744073709551616",
                                "1e309", "1e-9999", "NaN", "Infinity", "-Infinity",
                                "+1", "01", "-01", ".5", "1.", "1e", "1e+", "1.5x",
                                "1,5", "0x1p0"}) {
        Require(!Parse(invalid).ok, std::string("reject invalid or out-of-range literal ") + invalid);
    }
    for (const double invalid : {Double::infinity(), -Double::infinity(), Double::quiet_NaN()}) {
        std::string output;
        Require(!WriteTo(Value::Real(invalid), output) && Write(Value::Real(invalid)).empty(),
                "refuse to serialize a nonfinite double");
    }

    const double samples[] = {
        1.5, -125.0, 2.0, 0.0, -0.0, 0.1, std::nextafter(1.0, 2.0),
        (Double::max)(), (Double::lowest)(), (Double::min)(), Double::denorm_min(),
    };
    auto document = Value::Array();
    document.Push(Value::Signed(signed_min));
    document.Push(Value::Unsigned(unsigned_max));
    for (const double sample : samples) {
        const auto text = Write(Value::Real(sample));
        const auto parsed = Parse(text);
        Require(parsed.ok && parsed.value.IsReal() && parsed.value.AsReal() == sample &&
                    std::signbit(parsed.value.AsReal()) == std::signbit(sample),
                std::string("round trip finite double ") + text);
        document.Push(Value::Real(sample));
    }
    return Write(document);
}

}  // namespace

int main() {
    const char* previous = std::setlocale(LC_NUMERIC, nullptr);
    if (!previous) {
        Require(false, "read initial LC_NUMERIC");
        return 1;
    }

    std::string c_output;
    std::string comma_output;
    {
        const RestoreNumericLocale restore{previous};
        const bool c_locale = std::setlocale(LC_NUMERIC, "C") &&
            std::string_view(std::localeconv()->decimal_point) == ".";
        Require(c_locale, "select C numeric locale");
        if (c_locale) c_output = CheckNumbers();
        const bool comma_locale = UseCommaDecimal();
        Require(comma_locale, "select a numeric locale with a decimal comma");
        if (comma_locale) comma_output = CheckNumbers();
    }
    Require(!c_output.empty() && c_output == comma_output,
            "both locales produce the same nonempty JSON");
    if (failures != 0) return 1;
    std::cout << c_output << '\n' << comma_output << '\n';
    return 0;
}
