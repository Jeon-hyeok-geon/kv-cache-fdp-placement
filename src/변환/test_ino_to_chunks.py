"""ino_to_chunks.py 자체 점검: 지웠다가 다시 쓴 chunk가 수명 2개로 나뉘는지 본다.
사용: python test_ino_to_chunks.py   (통과하면 "통과"를 출력한다)
"""
from ino_to_chunks import convert

EV = [("1", "CREATE", "a"), ("1", "OPEN", "a"), ("2", "CREATE", "b"), ("3", "DELETE", "a"),
      ("4", "CREATE", "a"), ("5", "ACCESS", "a"), ("6", "DELETE", "a")]
# a는 1~3초, 4~6초 두 번 살았고 b는 끝까지 남는다
assert convert(EV) == [["a", "1", "3"], ["b", "2", ""], ["a#2", "4", "6"]], convert(EV)
print("통과")
