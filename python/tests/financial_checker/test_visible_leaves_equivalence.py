"""Independent OOXML goldens before visible-leaf iteration optimization.

The runtime profile identified repeated tag-set construction, not a financial
permission change. No source verdict or writing authority is cached here.
"""
import unittest
from lxml import etree as E
from bondbuddy_file_authoring.word_patch import W,q,leaves,paragraph_text


def sample():
    p=E.fromstring(('''<w:p xmlns:w="'''+W+'''" xmlns:a="urn:synthetic-drawing">
      <w:r><w:rPr><w:t id="property">hidden</w:t></w:rPr><w:t id="one">甲</w:t><w:tab id="tab"/><w:t id="two">乙😀</w:t><w:br w:type="page"/><w:br id="line"/><w:cr id="return"/><w:noBreakHyphen id="hyphen"/><w:instrText>hidden field</w:instrText><w:cr w:type="column"/></w:r>
      <w:del><w:r><w:delText>hidden</w:delText><w:t>also hidden</w:t></w:r></w:del>
      <w:moveFrom><w:r><w:t>hidden move</w:t></w:r></w:moveFrom>
      <w:ins><w:r><w:t id="insert">丙</w:t></w:r></w:ins>
      <w:moveTo><w:r><w:t id="moved">丁</w:t></w:r></w:moveTo>
      <w:r><w:drawing><a:object><w:txbxContent><w:p id="inner"><w:r><w:t id="story">另一个故事</w:t></w:r></w:p></w:txbxContent></a:object></w:drawing></w:r>
      <w:t id="orphan">unparented text</w:t><a:t>foreign story</a:t>
    </w:p>''').encode('utf-8'))
    return p,{n.get('id'):n for n in p.iter() if n.get('id')}


class VisibleLeafGoldenTests(unittest.TestCase):
    def test_literal_visibility_order_offsets_and_original_node_references(self):
        p,n=sample();before=E.tostring(p)
        expected=[('one','甲',0,1),('tab','\t',1,2),('two','乙😀',2,4),
                  ('line','\n',4,5),('return','\n',5,6),('hyphen','\u2011',6,7),
                  ('insert','丙',7,8),('moved','丁',8,9)]
        result=leaves(p);self.assertEqual([(t,lo,hi) for _,t,lo,hi in result],[(t,lo,hi) for _,t,lo,hi in expected])
        for (node,_,_,_),(ident,_,_,_) in zip(result,expected):self.assertIs(node,n[ident])
        self.assertEqual(paragraph_text(p),'甲\t乙😀\n\n\u2011丙丁');self.assertEqual(E.tostring(p),before)

    def test_nearest_paragraph_and_run_parent_boundaries_survive_namespaces(self):
        p,n=sample();self.assertEqual(leaves(n['inner']),[(n['story'],'另一个故事',0,6)])
        n['inner'].getparent().append(E.fromstring(('<w:t xmlns:w="'+W+'">outside run</w:t>').encode()))
        self.assertEqual(paragraph_text(n['inner']),'另一个故事')
        self.assertNotIn(n['story'],[r[0] for r in leaves(p)])
        # QName meaning is independent of the chosen namespace prefix.
        renamed=E.fromstring(E.tostring(p).replace(b'w:',b'x:').replace(b'xmlns:w=',b'xmlns:x='))
        self.assertEqual(paragraph_text(renamed),'甲\t乙😀\n\n\u2011丙丁')

    def test_live_mutations_empty_text_and_result_container_isolation(self):
        p,n=sample();first=leaves(p);first[0]=(None,'poison',-1,-1)
        self.assertEqual(leaves(p)[0],(n['one'],'甲',0,1))
        n['one'].text='新文字';n['two'].text='';n['line'].set(q('type'),'page')
        self.assertEqual(paragraph_text(p),'新文字\t\n\u2011丙丁')
        deletion=E.Element(q('del'));n['insert'].getparent().getparent().append(deletion)
        deletion.append(n['insert'].getparent())
        self.assertEqual(paragraph_text(p),'新文字\t\n\u2011丁')
        self.assertTrue(all(node.getparent().tag==q('r') for node,_,_,_ in leaves(p)))


if __name__=='__main__':unittest.main()