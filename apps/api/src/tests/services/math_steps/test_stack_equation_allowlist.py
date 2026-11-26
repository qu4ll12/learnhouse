"""The teacher-equation allowlist is the trust boundary in front of STACK/Maxima."""

import pytest

from src.services.courses.activities.math_steps import stack_v1
from src.services.courses.activities.math_steps.stack_v1 import (
    StackConfigurationError,
    validate_stack_equation,
)

SUPPORTED = [
    "x^2-4*x+1=0",  # irrational roots
    "x^2/(x-1)=1/(x-1)",  # unknown in the denominator
    "abs(x-1)=3",
    "-2*x>4",
    "x^2-5*x+6<0",
    "x+y=3 and x-y=1",
    "x^2-5*x+6=0",  # legacy stored equations
    "x^2 - 5*x + 6 = 0",
    "x^2+x+1=0",
    "-x^2+1000*x-250000=0",
    "x^2+6*x+9=0",
    "x^2<=0.5*x",
    "sqrt(2)*x=4",
    "(x-2)^2*(x+1)>=0",
    "x^2=1 or x^2=4",
]

# (equation, a fragment the teacher-facing reason must contain)
REJECTED = [
    ('system("ls")=1', "'\"'"),
    ("system(1)=1", "'system'"),
    ("x:1", "':'"),
    ("x=1;y=2", "';'"),
    ("x=1$", "'$'"),
    ("x=?", "'?'"),
    ("ev(x)=1", "'ev'"),
    ("x=%i", "'%'"),
    ("x=1'", "\"'\""),
    ('x="a"', "'\"'"),
    ("x=\\1", "'\\\\'"),
    ("x=1\ny=2", "'\\n'"),
    ("x=1\r", "'\\r'"),
    ("x\t=1", "'\\t'"),
    ("[x]=1", "'['"),
    ("x=1]", "']'"),
    ("x,y=1", "','"),
    ("x=1!", "'!'"),
    ("x=1#", "'#'"),
    ("x=1\x00", "\\x00"),
    ("x=١", "not allowed"),  # non-ASCII digit
    ("x =1", "not allowed"),  # non-breaking space
    ("nounand=1", "nounand"),
    ("x nounand y=1", "nounand"),
    ("xy=1", "'xy'"),
    ("e=x", "'e'"),
    ("pi*x=1", "'pi'"),
    ("sin(x)=0", "'sin'"),
    ("z=1", "'z'"),
    ("X=1", "'X'"),
    ("x=" + "1" * 7, "6 digits"),
    ("x=1." + "1" * 7, "6 digits"),
    ("x=1.", "not allowed"),
    ("x=.5", "not allowed"),
    ("x+" * 100 + "1=0", "longer than"),
    ("2^2^2^2=x", "Chained"),
    ("x^2^3=1", "Chained"),
    ("x^100=1", "exponent"),
    ("x^11=1", "exponent"),
    ("x^(2)=1", "exponent"),
    ("x^-1=1", "exponent"),
    ("x^2.5=1", "exponent"),
    ("x^=1", "exponent"),
    ("((((((x^2)^2)^2)^2)^2)^2)^2=1", "too many powers"),
    ("(x+1=0", "outside parentheses"),
    ("x+1=(0", "balanced"),
    ("x+1)=0", "balanced"),
    ("(x=1)", "outside parentheses"),
    ("2x=4", "*"),
    ("x2=4", "'x2'"),
    ("x(x+1)=0", "*"),
    ("(x+1)(x-1)=0", "*"),
    ("2(x+1)=0", "*"),
    ("x y=1", "*"),
    ("3 4=x", "*"),
    ("(x)2=1", "*"),
    ("xsqrt(2)=1", "'xsqrt'"),
    ("x*sqrt 2=1", "followed by ("),
    ("abs x=1", "followed by ("),
    ("sqrt(x+2)=x", "Square roots"),
    ("sqrt(abs(x))=1", "Square roots"),
    ("x=sqrt(x)", "Square roots"),
    ("x/0=1", "Division by zero"),
    ("", "empty"),
    ("   ", "empty"),
    ("1=1", "x or y"),
    ("2+2", "relation"),
    ("x", "relation"),
    ("x==1", "relation"),
    ("1<x<3", "relation"),
    ("=x", "relation"),
    ("x=", "complete"),
    ("x=+1", "Unexpected"),
    ("x+*1=0", "Unexpected"),
    ("x and y=1", "relation"),
    ("x=1 and", "relation"),
    ("and x=1", "relation"),
    ("x=1 and and y=2", "relation"),
    ("(x=1 and y=2)", "outside parentheses"),
    (None, "empty"),
    (5, "empty"),
]


@pytest.mark.parametrize("equation", SUPPORTED)
def test_supported_problems_pass(equation):
    validate_stack_equation(equation)


@pytest.mark.parametrize("equation,fragment", REJECTED)
def test_rejected_with_a_reason(equation, fragment):
    with pytest.raises(StackConfigurationError) as error:
        validate_stack_equation(equation)
    assert fragment in str(error.value)
    assert error.value.code != "invalid_config"  # the teacher UI translates every allowlist reason


def test_exactly_the_length_limit_passes():
    equation = "x=" + "1" * 6
    assert len(equation) <= stack_v1.MAX_STACK_EQUATION_CHARS
    validate_stack_equation(equation)
    padded = "x+" + "1+" * 97 + "11=0"
    assert len(padded) == stack_v1.MAX_STACK_EQUATION_CHARS
    validate_stack_equation(padded)
    with pytest.raises(StackConfigurationError):
        validate_stack_equation(padded + " ")


def test_task_contents_run_the_allowlist():
    with pytest.raises(StackConfigurationError):
        stack_v1.validate_stack_task_contents(
            {"checker_version": "stack_v1", "equation": 'system("ls")=1'}
        )


def test_question_definition_only_embeds_validated_text():
    definition = stack_v1._question_definition("x+y=3 and x-y=1 and x>0")
    assert "ta:[x+y=3 nounand x-y=1 nounand x>0];" in definition
    definition = stack_v1._question_definition("x=1 or x=2")
    assert "ta:[x=1 nounor x=2];" in definition
    assert "SOL=" not in definition
    solving = stack_v1._question_definition("x+y=3 and x-y=1", solve=True)
    assert "fourier_elim([x+y=3,x-y=1],[x,y])" in solving
    assert "SOL={#sol#}@@" in solving
