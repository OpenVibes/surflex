import 'package:flutter_test/flutter_test.dart';
import 'package:surflex/api.dart';

void main() {
  test('server addresses are normalised', () {
    expect(Api.normalise('100.64.1.2'), 'http://100.64.1.2:8830');
    expect(Api.normalise('100.64.1.2:9000'), 'http://100.64.1.2:9000');
    expect(Api.normalise('http://100.64.1.2:8830/'), 'http://100.64.1.2:8830');
    expect(Api.normalise('http://100.64.1.2:8830/app'), 'http://100.64.1.2:8830');
    expect(Api.normalise('https://surflex.example.com'), 'https://surflex.example.com');
    expect(Api.normalise('surflex.example.com'), 'http://surflex.example.com');
    expect(Api.normalise('  '), '');
  });
}
